<?php

use PhpParser\Node;
use PhpParser\ParserFactory;

if ($argc < 2) {
    fwrite(STDERR, "Usage: php ast_dump.php <file.php>\n");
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

$file = $argv[1];
$code = file_get_contents($file);
if ($code === false) {
    fwrite(STDERR, "Cannot read file: $file\n");
    exit(3);
}

$parser = (new ParserFactory())->createForNewestSupportedVersion();

try {
    $ast = $parser->parse($code);
} catch (Throwable $e) {
    fwrite(STDERR, $e->getMessage() . "\n");
    exit(4);
}

function node_to_array($node) {
    if ($node instanceof Node) {
        $out = ['nodeType' => $node->getType()];
        foreach ($node->getSubNodeNames() as $name) {
            $out[$name] = node_to_array($node->$name);
        }
        return $out;
    }
    if (is_array($node)) {
        $res = [];
        foreach ($node as $k => $v) {
            $res[$k] = node_to_array($v);
        }
        return $res;
    }
    if (is_object($node) && method_exists($node, '__toString')) {
        return (string)$node;
    }
    return $node;
}

$payload = node_to_array(['nodeType' => 'Stmt_List', 'stmts' => $ast]);
$json = json_encode(
    $payload,
    JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR
);
if ($json === false) {
    fwrite(STDERR, "json_encode failed: " . json_last_error_msg() . "\n");
    exit(5);
}

echo $json;
