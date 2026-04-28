<?php

declare(strict_types=1);

use PhpParser\Node;
use PhpParser\Node\Arg;
use PhpParser\Node\Expr;
use PhpParser\Node\Identifier;
use PhpParser\Node\Name;
use PhpParser\Node\Scalar;
use PhpParser\Node\Stmt;
use PhpParser\ParserFactory;
use PhpParser\PrettyPrinter\Standard;

if ($argc < 3) {
    fwrite(STDERR, "Usage: php astsm_rewrite.php <input.php> <output.php>\n");
    exit(1);
}

$autoload = __DIR__ . '/vendor/autoload.php';
if (!file_exists($autoload)) {
    $autoload = dirname(__DIR__, 2) . '/vendor/autoload.php';
}
if (!file_exists($autoload)) {
    fwrite(STDERR, "Missing composer autoload for nikic/php-parser\n");
    exit(2);
}
require $autoload;

$inputFile = $argv[1];
$outputFile = $argv[2];
$code = file_get_contents($inputFile);
if ($code === false) {
    fwrite(STDERR, "Cannot read file: $inputFile\n");
    exit(3);
}

$parser = (new ParserFactory())->createForNewestSupportedVersion();

try {
    // Algorithm 1 (ASTSM): parse raw PHP source into AST before simplification.
    $stmts = $parser->parse($code);
} catch (Throwable $e) {
    fwrite(STDERR, "Parse failed: " . $e->getMessage() . "\n");
    exit(4);
}

if (!is_array($stmts)) {
    $stmts = [];
}

const SAFE_FUNCTIONS = [
    'base64_encode' => true,
    'base64_decode' => true,
    'urlencode' => true,
    'urldecode' => true,
    'md5' => true,
    'chr' => true,
    'ord' => true,
    'substr' => true,
    'strrev' => true,
    'str_rot13' => true,
    'gzinflate' => true,
    'gzdeflate' => true,
    'gzcompress' => true,
    'gzuncompress' => true,
    'trim' => true,
    'implode' => true,
    'str_replace' => true,
    'substr_replace' => true,
];

const CONTROLLABLE_INPUTS = [
    '_GET' => true,
    '_POST' => true,
    '_REQUEST' => true,
    '_COOKIE' => true,
    '_SESSION' => true,
    '_SERVER' => true,
    '_ENV' => true,
];

$state = [
    'q' => [],
    'q_used' => [],
    'r' => [],
    'r_called' => [],
    'z' => [],
    'scalar_pool' => [],
    'scalar_use_count' => [],
    'scalar_ref_count' => 0,
    'scalar_removed' => 0,
    'custom_inline_count' => 0,
    'custom_inline_failed' => 0,
    'custom_active' => [],
];

function isVarNode(mixed $node): bool
{
    return $node instanceof Expr\Variable && is_string($node->name);
}

function varNameOf(mixed $node): ?string
{
    if ($node instanceof Expr\Variable && is_string($node->name)) {
        return $node->name;
    }
    return null;
}

function exprToScalarValue(mixed $node): mixed
{
    if ($node instanceof Node && $node->hasAttribute('astsm_scalar_value')) {
        return $node->getAttribute('astsm_scalar_value');
    }
    if ($node instanceof Scalar\String_) {
        return $node->value;
    }
    if ($node instanceof Scalar\Int_) {
        return $node->value;
    }
    if ($node instanceof Scalar\Float_) {
        return $node->value;
    }
    if ($node instanceof Expr\ConstFetch) {
        $name = strtolower($node->name->toString());
        if ($name === 'true') {
            return true;
        }
        if ($name === 'false') {
            return false;
        }
    }
    return null;
}

function isBooleanScalar(mixed $value): bool
{
    return is_bool($value);
}

function scalarToNode(mixed $value): Node
{
    if (is_array($value)) {
        $items = [];
        foreach ($value as $key => $item) {
            $keyNode = is_int($key) ? new Scalar\Int_($key) : new Scalar\String_((string)$key);
            $items[] = new Expr\ArrayItem(scalarToNode($item), $keyNode);
        }
        return new Expr\Array_($items);
    }
    if (is_bool($value)) {
        return new Expr\ConstFetch(new Name($value ? 'true' : 'false'));
    }
    if (is_int($value)) {
        return new Scalar\Int_($value);
    }
    if (is_float($value)) {
        return new Scalar\Float_($value);
    }
    return new Scalar\String_((string)$value);
}

function scalarKey(mixed $value): string
{
    $encoded = json_encode($value, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    return $encoded === false ? serialize($value) : $encoded;
}

function registerScalar(array &$state, mixed $value): int
{
    $key = scalarKey($value);
    if (!array_key_exists($key, $state['scalar_pool'])) {
        $ref = count($state['scalar_pool']);
        $state['scalar_pool'][$key] = $ref;
        $state['scalar_use_count'][$ref] = 0;
    }
    $state['scalar_ref_count']++;
    $ref = (int)$state['scalar_pool'][$key];
    if (!array_key_exists($ref, $state['scalar_use_count'])) {
        $state['scalar_use_count'][$ref] = 0;
    }
    return $ref;
}

function makeScalarReferenceNode(mixed $value, array &$state): Node
{
    $ref = registerScalar($state, $value);
    $node = scalarToNode($value);
    $node->setAttribute('astsm_scalar_ref', $ref);
    $node->setAttribute('astsm_scalar_value', $value);
    return $node;
}

function scalarToTrackedNode(mixed $value, array &$state): Node
{
    if (is_array($value)) {
        $items = [];
        foreach ($value as $key => $item) {
            $items[] = new Expr\ArrayItem(
                scalarToTrackedNode($item, $state),
                scalarToTrackedNode($key, $state),
            );
        }
        return new Expr\Array_($items);
    }
    return makeScalarReferenceNode($value, $state);
}

function exprContainsControllableInput(mixed $node): bool
{
    if ($node instanceof Expr\Variable && is_string($node->name) && isset(CONTROLLABLE_INPUTS[$node->name])) {
        return true;
    }
    if ($node instanceof Node) {
        foreach ($node->getSubNodeNames() as $name) {
            $value = $node->$name;
            if (exprContainsControllableInput($value)) {
                return true;
            }
        }
    } elseif (is_array($node)) {
        foreach ($node as $item) {
            if (exprContainsControllableInput($item)) {
                return true;
            }
        }
    }
    return false;
}

function funcNameOf(mixed $node): ?string
{
    if ($node instanceof Name) {
        return strtolower($node->toString());
    }
    if ($node instanceof Identifier) {
        return strtolower($node->toString());
    }
    return null;
}

function applyBinary(string $op, mixed $left, mixed $right): mixed
{
    try {
        return match ($op) {
            'plus' => $left + $right,
            'concat' => (string)$left . (string)$right,
            'minus' => $left - $right,
            'mul' => $left * $right,
            default => null,
        };
    } catch (Throwable) {
        return null;
    }
}

function arrayNodeToValue(mixed $node): ?array
{
    if (!($node instanceof Expr\Array_)) {
        return null;
    }
    $items = [];
    foreach ($node->items as $item) {
        if ($item === null || $item->value === null) {
            return null;
        }
        $value = nodeToValue($item->value);
        if ($value === null && !is_bool($value)) {
            return null;
        }
        $key = $item->key === null ? count($items) : nodeToValue($item->key);
        if ($key === null && $item->key !== null) {
            return null;
        }
        $items[$key] = $value;
    }
    return $items;
}

function nodeToValue(mixed $node): mixed
{
    if ($node instanceof Arg) {
        return nodeToValue($node->value);
    }
    $scalarValue = exprToScalarValue($node);
    if ($scalarValue !== null || is_bool($scalarValue)) {
        return $scalarValue;
    }
    $arrayValue = arrayNodeToValue($node);
    if ($arrayValue !== null) {
        return $arrayValue;
    }
    return null;
}

function isScalarExpressionNode(mixed $node): bool
{
    if ($node instanceof Scalar) {
        return true;
    }
    if ($node instanceof Expr\Array_) {
        return true;
    }
    if ($node instanceof Expr\ConstFetch) {
        $value = exprToScalarValue($node);
        return $value !== null || is_bool($value);
    }
    return false;
}

function evaluateSafeFunctionCall(Expr\FuncCall $node, array &$state): ?Node
{
    $fnName = funcNameOf($node->name);
    if ($fnName === null || !isset(SAFE_FUNCTIONS[$fnName]) || !function_exists($fnName)) {
        return null;
    }

    $args = [];
    foreach ($node->args as $arg) {
        $value = nodeToValue($arg);
        if ($value === null && !is_bool($value)) {
            return null;
        }
        $args[] = $value;
    }

    try {
        $result = call_user_func_array($fnName, $args);
    } catch (Throwable) {
        return null;
    }

    return scalarToTrackedNode($result, $state);
}

function cloneNodeTree(mixed $node): mixed
{
    $encoded = @serialize($node);
    if (!is_string($encoded)) {
        return null;
    }
    return @unserialize($encoded, ['allowed_classes' => true]);
}

function paramNameOf(mixed $param): ?string
{
    if ($param instanceof Node\Param && isVarNode($param->var)) {
        return varNameOf($param->var);
    }
    return null;
}

function substituteCustomBindings(mixed $node, array $bindings): mixed
{
    if (is_array($node)) {
        foreach ($node as $idx => $item) {
            $node[$idx] = substituteCustomBindings($item, $bindings);
        }
        return $node;
    }
    if (!($node instanceof Node)) {
        return $node;
    }

    if (isVarNode($node)) {
        $name = varNameOf($node);
        if ($name !== null && array_key_exists($name, $bindings)) {
            return cloneNodeTree($bindings[$name]);
        }
        return $node;
    }

    foreach ($node->getSubNodeNames() as $name) {
        $node->$name = substituteCustomBindings($node->$name, $bindings);
    }
    return $node;
}

function inlineCustomFunctionCall(Expr\FuncCall $call, Stmt\Function_ $fnDef, array &$state): ?Node
{
    $fnName = strtolower($fnDef->name->toString());
    if (isset($state['custom_active'][$fnName])) {
        $state['custom_inline_failed']++;
        return null;
    }

    if ($fnDef->byRef || count($fnDef->stmts) < 1) {
        $state['custom_inline_failed']++;
        return null;
    }

    $body = $fnDef->stmts;
    $lastStmt = $body[count($body) - 1];
    if (!($lastStmt instanceof Stmt\Return_) || $lastStmt->expr === null) {
        $state['custom_inline_failed']++;
        return null;
    }

    if (count($fnDef->params) !== count($call->args)) {
        $state['custom_inline_failed']++;
        return null;
    }

    $bindings = [];
    $localState = $state;
    $localState['q_used'] = [];
    $localState['custom_active'][$fnName] = true;

    foreach ($fnDef->params as $idx => $param) {
        if (!($param instanceof Node\Param) || $param->byRef || $param->variadic) {
            $state['custom_inline_failed']++;
            return null;
        }
        $paramName = paramNameOf($param);
        if ($paramName === null) {
            $state['custom_inline_failed']++;
            return null;
        }

        $arg = $call->args[$idx] ?? null;
        if (!($arg instanceof Arg)) {
            $state['custom_inline_failed']++;
            return null;
        }

        $bindings[$paramName] = cloneNodeTree($arg->value);
        $argValue = nodeToValue($arg);
        if ($argValue !== null || is_bool($argValue)) {
            $localState['q'][$paramName] = $argValue;
        } else {
            unset($localState['q'][$paramName]);
        }
    }

    for ($i = 0; $i < count($body) - 1; $i++) {
        $stmt = cloneNodeTree($body[$i]);
        if (!($stmt instanceof Stmt\Expression) || !($stmt->expr instanceof Expr\Assign || $stmt->expr instanceof Expr\AssignOp)) {
            $state['custom_inline_failed']++;
            return null;
        }
        $stmt = substituteCustomBindings($stmt, $bindings);
        $stmt = astsm_walk($stmt, $localState);
        if ($stmt !== null && !isTrackedQBindingStatement($stmt)) {
            $state['custom_inline_failed']++;
            return null;
        }
    }

    $expr = cloneNodeTree($lastStmt->expr);
    if (!($expr instanceof Node)) {
        $state['custom_inline_failed']++;
        return null;
    }

    $expr = substituteCustomBindings($expr, $bindings);
    $expr = astsm_walk($expr, $localState);

    $arrayValue = arrayNodeToValue($expr);
    if ($arrayValue !== null) {
        $state['custom_inline_count']++;
        return scalarToTrackedNode($arrayValue, $state);
    }

    $scalarValue = exprToScalarValue($expr);
    if ($scalarValue !== null || is_bool($scalarValue)) {
        $state['custom_inline_count']++;
        return scalarToTrackedNode($scalarValue, $state);
    }

    if ($expr instanceof Node) {
        $state['custom_inline_count']++;
        return $expr;
    }

    $state['custom_inline_failed']++;
    return null;
}

function collectTrackedScalarRefs(mixed $node, array &$refs): void
{
    if (is_array($node)) {
        foreach ($node as $item) {
            collectTrackedScalarRefs($item, $refs);
        }
        return;
    }
    if (!($node instanceof Node)) {
        return;
    }

    if ($node->hasAttribute('astsm_scalar_ref')) {
        $refs[(int)$node->getAttribute('astsm_scalar_ref')] = true;
    }

    foreach ($node->getSubNodeNames() as $name) {
        collectTrackedScalarRefs($node->$name, $refs);
    }
}

function isTrackedQBindingStatement(mixed $node): bool
{
    return $node instanceof Stmt\Expression
        && $node->expr instanceof Expr
        && $node->expr->hasAttribute('astsm_q_binding');
}

function collectScalarUsage(mixed $node, array &$state, bool $countRefs = true): void
{
    if (is_array($node)) {
        foreach ($node as $item) {
            collectScalarUsage($item, $state, $countRefs);
        }
        return;
    }
    if (!($node instanceof Node)) {
        return;
    }

    if ($countRefs && $node->hasAttribute('astsm_scalar_ref')) {
        $ref = (int)$node->getAttribute('astsm_scalar_ref');
        $state['scalar_use_count'][$ref] = ($state['scalar_use_count'][$ref] ?? 0) + 1;
    }

    if ($node instanceof Stmt\Expression && isScalarExpressionNode($node->expr)) {
        collectScalarUsage($node->expr, $state, false);
        return;
    }

    foreach ($node->getSubNodeNames() as $name) {
        collectScalarUsage($node->$name, $state, true);
    }
}

function pruneUnreferencedScalarStatements(mixed $node, array &$state): mixed
{
    if (is_array($node)) {
        $items = [];
        foreach ($node as $item) {
            $out = pruneUnreferencedScalarStatements($item, $state);
            if (is_array($out)) {
                foreach ($out as $nested) {
                    if ($nested !== null) {
                        $items[] = $nested;
                    }
                }
            } elseif ($out !== null) {
                $items[] = $out;
            }
        }
        return $items;
    }

    if (!($node instanceof Node)) {
        return $node;
    }

    foreach ($node->getSubNodeNames() as $name) {
        $node->$name = pruneUnreferencedScalarStatements($node->$name, $state);
    }

    if ($node instanceof Stmt\Expression && isScalarExpressionNode($node->expr)) {
        $refs = [];
        collectTrackedScalarRefs($node->expr, $refs);
        $externallyUsed = false;
        foreach (array_keys($refs) as $ref) {
            if (($state['scalar_use_count'][(int)$ref] ?? 0) > 0) {
                $externallyUsed = true;
                break;
            }
        }
        if (!$externallyUsed) {
            $state['scalar_removed']++;
            return null;
        }
    }

    return $node;
}

function pruneTrackedQBindingStatements(mixed $node, array &$state): mixed
{
    if (is_array($node)) {
        $items = [];
        foreach ($node as $item) {
            $out = pruneTrackedQBindingStatements($item, $state);
            if (is_array($out)) {
                foreach ($out as $nested) {
                    if ($nested !== null) {
                        $items[] = $nested;
                    }
                }
            } elseif ($out !== null) {
                $items[] = $out;
            }
        }
        return $items;
    }

    if (!($node instanceof Node)) {
        return $node;
    }

    foreach ($node->getSubNodeNames() as $name) {
        $node->$name = pruneTrackedQBindingStatements($node->$name, $state);
    }

    if (isTrackedQBindingStatement($node)) {
        $boundVar = $node->expr->getAttribute('astsm_bound_var');
        if (is_string($boundVar) && isset($state['q_used'][$boundVar])) {
            return null;
        }
    }

    return $node;
}

function mergeStatementBlocks(mixed ...$blocks): array
{
    $merged = [];
    foreach ($blocks as $block) {
        if ($block === null) {
            continue;
        }
        if (is_array($block)) {
            foreach ($block as $item) {
                if ($item !== null) {
                    $merged[] = $item;
                }
            }
            continue;
        }
        $merged[] = $block;
    }
    return $merged;
}

function shouldSkipWalkChild(Node $node, string $name): bool
{
    if ($node instanceof Expr\Assign && $name === 'var') {
        return true;
    }
    if ($node instanceof Expr\AssignRef) {
        return true;
    }
    if ($node instanceof Expr\AssignOp && $name === 'var') {
        return true;
    }
    if ($node instanceof Node\StaticVar && $name === 'var') {
        return true;
    }
    if ($node instanceof Node\ClosureUse && $name === 'var') {
        return true;
    }
    if ($node instanceof Stmt\Global_) {
        return true;
    }
    if (($node instanceof Expr\PreInc || $node instanceof Expr\PostInc || $node instanceof Expr\PreDec || $node instanceof Expr\PostDec) && $name === 'var') {
        return true;
    }
    if ($node instanceof Stmt\Foreach_ && ($name === 'keyVar' || $name === 'valueVar')) {
        return true;
    }
    if ($node instanceof Node\Param && $name === 'var') {
        return true;
    }
    return false;
}

function astsm_walk(mixed $node, array &$state): mixed
{
    if (is_array($node)) {
        $items = [];
        foreach ($node as $item) {
            $out = astsm_walk($item, $state);
            if (is_array($out)) {
                foreach ($out as $nested) {
                    if ($nested !== null) {
                        $items[] = $nested;
                    }
                }
            } elseif ($out !== null) {
                $items[] = $out;
            }
        }
        return $items;
    }

    if (!($node instanceof Node)) {
        return $node;
    }

    foreach ($node->getSubNodeNames() as $name) {
        if (shouldSkipWalkChild($node, $name)) {
            continue;
        }
        $node->$name = astsm_walk($node->$name, $state);
    }

    // Algorithm 2 (handle_Statement): for conditional statements that involve
    // controllable input, keep the branch structure after child simplification
    // instead of flattening all branches into one linear block. This stays
    // closer to the paper wording: detect controllable input around the
    // condition/branches without speculatively executing every path.
    if ($node instanceof Stmt\If_) {
        $allBlocks = [$node->stmts];
        foreach ($node->elseifs as $elseif) {
            $allBlocks[] = $elseif->stmts;
        }
        if ($node->else !== null) {
            $allBlocks[] = $node->else->stmts;
        }

        if (exprContainsControllableInput($node->cond) || exprContainsControllableInput($allBlocks)) {
            return $node;
        }

        $condValue = exprToScalarValue($node->cond);
        if (isBooleanScalar($condValue)) {
            if ($condValue === true) {
                return mergeStatementBlocks($node->stmts);
            }

            foreach ($node->elseifs as $elseif) {
                $elseifCond = exprToScalarValue($elseif->cond);
                if ($elseifCond === true) {
                    return mergeStatementBlocks($elseif->stmts);
                }
                if (!isBooleanScalar($elseifCond)) {
                    $node->elseifs = [$elseif];
                    $node->else = null;
                    return $node;
                }
            }

            if ($node->else !== null) {
                return mergeStatementBlocks($node->else->stmts);
            }

            return null;
        }
        return $node;
    }

    if ($node instanceof Stmt\ElseIf_) {
        return $node;
    }

    if ($node instanceof Scalar) {
        $scalarValue = exprToScalarValue($node);
        if ($scalarValue !== null || is_bool($scalarValue)) {
            return makeScalarReferenceNode($scalarValue, $state);
        }
        return $node;
    }

    if ($node instanceof Expr\ConstFetch) {
        $scalarValue = exprToScalarValue($node);
        if ($scalarValue !== null || is_bool($scalarValue)) {
            return scalarToTrackedNode($scalarValue, $state);
        }
        return $node;
    }

    if ($node instanceof Stmt\Expression) {
        if ($node->expr->hasAttribute('astsm_drop_stmt')) {
            return null;
        }
        return $node;
    }

    // Algorithm 2: custom function definitions are stored in R and removed
    // from the simplified AST.
    if ($node instanceof Stmt\Function_) {
        $name = strtolower($node->name->toString());
        $state['r'][$name] = $node;
        return null;
    }

    // Algorithm 3 (handle_Expression): assignment simplification.
    // Propagate known scalar values through variable-to-variable assignments.
    if ($node instanceof Expr\Assign && isVarNode($node->var)) {
        $varName = varNameOf($node->var);
        if (isVarNode($node->expr)) {
            $exprName = varNameOf($node->expr);
            if ($exprName !== null && array_key_exists($exprName, $state['q'])) {
                $node->expr = scalarToTrackedNode($state['q'][$exprName], $state);
            }
        }
        $arrayValue = arrayNodeToValue($node->expr);
        $scalarValue = exprToScalarValue($node->expr);
        if ($varName !== null) {
            if ($arrayValue !== null) {
                $state['q'][$varName] = $arrayValue;
                $node->setAttribute('astsm_q_binding', true);
                $node->setAttribute('astsm_bound_var', $varName);
                return $node;
            }
            if ($scalarValue !== null || is_bool($scalarValue)) {
                $state['q'][$varName] = $scalarValue;
                $node->setAttribute('astsm_q_binding', true);
                $node->setAttribute('astsm_bound_var', $varName);
                return $node;
            } else {
                unset($state['q'][$varName]);
            }
        }
        return $node;
    }

    // Algorithm 3 (handle_Expression): simplify compound assignments
    // such as +=, -=, *=, .= when both sides can be resolved to scalars.
    if ($node instanceof Expr\AssignOp && isVarNode($node->var)) {
        $varName = varNameOf($node->var);
        if (property_exists($node, 'expr') && isVarNode($node->expr)) {
            $exprName = varNameOf($node->expr);
            if ($exprName !== null && array_key_exists($exprName, $state['q'])) {
                $node->expr = scalarToTrackedNode($state['q'][$exprName], $state);
            }
        }
        $leftVal = ($varName !== null && array_key_exists($varName, $state['q'])) ? $state['q'][$varName] : null;
        $rightVal = property_exists($node, 'expr') ? exprToScalarValue($node->expr) : null;
        $op = match (true) {
            $node instanceof Expr\AssignOp\Plus => 'plus',
            $node instanceof Expr\AssignOp\Minus => 'minus',
            $node instanceof Expr\AssignOp\Mul => 'mul',
            $node instanceof Expr\AssignOp\Concat => 'concat',
            default => null,
        };
        if ($varName !== null) {
            if ($leftVal !== null && $rightVal !== null && $op !== null) {
                $computed = applyBinary($op, $leftVal, $rightVal);
                if ($computed !== null) {
                    $state['q'][$varName] = $computed;
                    $node->setAttribute('astsm_q_binding', true);
                    $node->setAttribute('astsm_bound_var', $varName);
                    return $node;
                }
            }
            unset($state['q'][$varName]);
        }
        return $node;
    }

    if ($node instanceof Expr\Variable && is_string($node->name)) {
        if (array_key_exists($node->name, $state['q'])) {
            $state['q_used'][$node->name] = true;
            return scalarToTrackedNode($state['q'][$node->name], $state);
        }
        return $node;
    }

    if ($node instanceof Expr\ArrayDimFetch && isVarNode($node->var)) {
        $name = varNameOf($node->var);
        $idx = exprToScalarValue($node->dim);
        if ($name !== null && $idx !== null && array_key_exists($name, $state['q']) && is_array($state['q'][$name])) {
            $items = $state['q'][$name];
            if (array_key_exists($idx, $items)) {
                return scalarToTrackedNode($items[$idx], $state);
            }
        }
        return $node;
    }

    if ($node instanceof Expr\Array_) {
        $arrayValue = arrayNodeToValue($node);
        if ($arrayValue !== null) {
            return scalarToNode($arrayValue);
        }
        return $node;
    }

    // Algorithm 3 (handle_Expression): simplify binary expressions.
    // This is where constant propagation + constant folding happen.
    if ($node instanceof Expr\BinaryOp) {
        foreach (['left', 'right'] as $side) {
            if (isVarNode($node->$side)) {
                $name = varNameOf($node->$side);
                if ($name !== null && array_key_exists($name, $state['q'])) {
                    $state['q_used'][$name] = true;
                    $node->$side = scalarToTrackedNode($state['q'][$name], $state);
                }
            }
        }
        $leftVal = exprToScalarValue($node->left);
        $rightVal = exprToScalarValue($node->right);
        $op = match (true) {
            $node instanceof Expr\BinaryOp\Plus => 'plus',
            $node instanceof Expr\BinaryOp\Concat => 'concat',
            $node instanceof Expr\BinaryOp\Minus => 'minus',
            $node instanceof Expr\BinaryOp\Mul => 'mul',
            default => null,
        };
        if ($leftVal !== null && $rightVal !== null && $op !== null) {
            $computed = applyBinary($op, $leftVal, $rightVal);
            if ($computed !== null) {
                return scalarToTrackedNode($computed, $state);
            }
        }
        return $node;
    }

    // Algorithm 3 (handle_Expression): track function calls.
    // Safe functions are preserved; other calls are recorded as potentially
    // meaningful behavior for later analysis.
    if ($node instanceof Expr\FuncCall) {
        $fnName = funcNameOf($node->name);
        if ($fnName !== null && isset($state['r'][$fnName])) {
            $state['r_called'][$fnName] = true;
            $fnDef = $state['r'][$fnName];
            if ($fnDef instanceof Stmt\Function_) {
                $expected = count($fnDef->params);
                $actual = count($node->args);
                if ($expected !== $actual) {
                    $state['z'][$fnName] = true;
                    return $node;
                }
                $inlined = inlineCustomFunctionCall($node, $fnDef, $state);
                if ($inlined instanceof Node) {
                    return $inlined;
                }
            }
        }
        $evaluated = evaluateSafeFunctionCall($node, $state);
        if ($evaluated !== null) {
            return $evaluated;
        }
        if ($fnName !== null && isset(SAFE_FUNCTIONS[$fnName])) {
            return $node;
        }
        return $node;
    }

    return $node;
}

function handle_Statement(mixed $node, array &$state): mixed
{
    return astsm_walk($node, $state);
}

function handle_Expression(mixed $node, array &$state): mixed
{
    return astsm_walk($node, $state);
}

function handle_Scalar(mixed $node, array &$state): mixed
{
    return astsm_walk($node, $state);
}

function ASTSM(mixed $ast, array &$state): mixed
{
    return astsm_walk($ast, $state);
}

// Algorithm 1 (ASTSM): recursively simplify the full AST.
$simplified = ASTSM($stmts, $state);
if (!is_array($simplified)) {
    $simplified = [];
}
collectScalarUsage($simplified, $state);
$simplified = pruneTrackedQBindingStatements($simplified, $state);
$simplified = pruneUnreferencedScalarStatements($simplified, $state);
if (!is_array($simplified)) {
    $simplified = [];
}

$printer = new Standard();
// Algorithm 1 (ASTSM): convert the simplified AST back into PHP source
// because VLD can only consume PHP code, not AST/JSON directly.
$rendered = $printer->prettyPrintFile($simplified);

$outDir = dirname($outputFile);
if (!is_dir($outDir) && !mkdir($outDir, 0777, true) && !is_dir($outDir)) {
    fwrite(STDERR, "Cannot create output directory: $outDir\n");
    exit(5);
}

if (file_put_contents($outputFile, $rendered) === false) {
    fwrite(STDERR, "Cannot write file: $outputFile\n");
    exit(6);
}

$payload = [
    'output_php' => $outputFile,
    'q_size' => count($state['q']),
    'r_size' => count($state['r']),
    'z_size' => count($state['z']),
    'q_used' => array_values(array_keys($state['q_used'])),
    'r_called' => array_values(array_keys($state['r_called'])),
    'scalar_pool_size' => count($state['scalar_pool']),
    'scalar_use_count' => $state['scalar_use_count'],
    'scalar_ref_count' => (int)$state['scalar_ref_count'],
    'scalar_removed' => (int)$state['scalar_removed'],
    'custom_inline_count' => (int)$state['custom_inline_count'],
    'custom_inline_failed' => (int)$state['custom_inline_failed'],
];

$json = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
if ($json === false) {
    fwrite(STDERR, "json_encode failed: " . json_last_error_msg() . "\n");
    exit(7);
}

echo $json;
