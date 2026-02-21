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
    assert second["value"] == 3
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
    assert "evil_wrap" in state.r
    assert "evil_wrap" in state.r_called
