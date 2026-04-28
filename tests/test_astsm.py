from src.astsm.simplifier import simplify_ast


def test_astsm_replaces_variable_in_binaryop():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {
                "nodeType": "Expr_Assign",
                "var": {"nodeType": "Expr_Variable", "name": "a"},
                "expr": {"nodeType": "Scalar_Number", "value": 1},
            },
            {
                "nodeType": "Expr_BinaryOp_Plus",
                "left": {"nodeType": "Expr_Variable", "name": "a"},
                "right": {"nodeType": "Scalar_Number", "value": 2},
            },
        ],
    }

    out, state = simplify_ast(ast)
    second = out["stmts"][1]
    assert second["nodeType"] == "Scalar_Number"
    assert second["__astsm_scalar_value__"] == 3
    assert "a" in state.q


def test_astsm_extracts_custom_function_definition():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {"nodeType": "Stmt_Function", "name": "evil_wrap", "stmts": []},
            {
                "nodeType": "Expr_FuncCall",
                "name": "evil_wrap",
                "args": [],
            },
        ],
    }

    out, state = simplify_ast(ast)
    assert len(out["stmts"]) == 1
    assert "evil_wrap" not in state.r
    assert "evil_wrap" in state.r_called


def test_astsm_flattens_conditional_with_controllable_input():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {
                "nodeType": "Stmt_If",
                "cond": {"nodeType": "Expr_Variable", "name": "_GET"},
                "stmts": [
                    {"nodeType": "Stmt_Expression", "expr": {"nodeType": "Expr_Variable", "name": "a"}},
                ],
                "elseifs": [],
                "else": {
                    "nodeType": "Stmt_Else",
                    "stmts": [
                        {"nodeType": "Stmt_Expression", "expr": {"nodeType": "Expr_Variable", "name": "b"}},
                    ],
                },
            },
        ],
    }

    out, _state = simplify_ast(ast)
    assert len(out["stmts"]) == 2
    assert out["stmts"][0]["nodeType"] == "Stmt_Expression"
    assert out["stmts"][1]["nodeType"] == "Stmt_Expression"


def test_astsm_evaluates_safe_builtin_function_in_assignment():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {
                "nodeType": "Expr_Assign",
                "var": {"nodeType": "Expr_Variable", "name": "decoded"},
                "expr": {
                    "nodeType": "Expr_FuncCall",
                    "name": "base64_decode",
                    "args": [
                        {"nodeType": "Arg", "value": {"nodeType": "Scalar_String", "value": "YQ=="}},
                    ],
                },
            },
            {"nodeType": "Expr_Variable", "name": "decoded"},
        ],
    }

    out, state = simplify_ast(ast)
    assert state.q["decoded"] == "a"
    assert out["stmts"][0]["nodeType"] == "Expr_Assign"
    assert out["stmts"][1]["nodeType"] == "Scalar_Number"
    assert out["stmts"][1]["__astsm_scalar_value__"] == "a"


def test_astsm_tracks_and_removes_scalar_expression_statements():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {"nodeType": "Stmt_Expression", "expr": {"nodeType": "Scalar_String", "value": "dead"}},
            {"nodeType": "Stmt_Expression", "expr": {"nodeType": "Scalar_Number", "value": 7}},
        ],
    }

    out, _state = simplify_ast(ast)
    assert out["stmts"] == []
    assert out["astsm_meta"]["scalar_pool_size"] >= 2
    assert out["astsm_meta"]["scalar_removed"] == 2



def test_astsm_removes_called_custom_function_from_r_without_inlining():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {
                "nodeType": "Stmt_Function",
                "name": "evil_wrap",
                "params": [
                    {"nodeType": "Param", "var": {"nodeType": "Expr_Variable", "name": "x"}},
                ],
                "stmts": [
                    {"nodeType": "Stmt_Return", "expr": {"nodeType": "Expr_Variable", "name": "x"}},
                ],
            },
            {
                "nodeType": "Expr_FuncCall",
                "name": "evil_wrap",
                "args": [
                    {"nodeType": "Arg", "value": {"nodeType": "Scalar_String", "value": "payload"}},
                ],
            },
        ],
    }

    out, state = simplify_ast(ast)
    assert len(out["stmts"]) == 1
    assert out["stmts"][0]["nodeType"] == "Expr_FuncCall"
    assert "evil_wrap" in state.r_called
    assert "evil_wrap" not in state.r


def test_astsm_replaces_scalar_with_reference_position_but_keeps_actual_value_for_analysis():
    ast = {
        "nodeType": "Stmt_List",
        "stmts": [
            {
                "nodeType": "Expr_BinaryOp_Concat",
                "left": {"nodeType": "Scalar_String", "value": "ab"},
                "right": {"nodeType": "Scalar_String", "value": "cd"},
            },
        ],
    }

    out, state = simplify_ast(ast)
    first = out["stmts"][0]
    assert first["nodeType"] == "Scalar_Number"
    assert first["__astsm_scalar_value__"] == "abcd"
    assert state.scalar_pool
