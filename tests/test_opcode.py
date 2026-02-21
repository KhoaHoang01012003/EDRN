from src.opcode.extractor import parse_vld_output


def test_parse_vld_output_extracts_opcode_tokens():
    text = """
Finding entry points
Branch analysis from position: 0
    0     0     0        ASSIGN                                                   !0, 'abc'
    1     1     0        CONCAT                                                   ~1, !0, 'x'
    2     2     0      > RETURN                                                   1
"""
    tokens = parse_vld_output(text)
    assert tokens == ["ASSIGN", "CONCAT", "RETURN"]


def test_parse_vld_output_realistic_stderr_table():
    text = """
line      #* E I O op                               fetch          ext  return  operands
-----------------------------------------------------------------------------------------
   41     0  E >   DECLARE_CLASS                                                'a', 'b'
   60     3        ASSIGN_OBJ                                                   'id'
          4        OP_DATA                                                      !0
  125     1      > RETURN                                                       1
"""
    tokens = parse_vld_output(text)
    assert tokens == ["DECLARE_CLASS", "ASSIGN_OBJ", "OP_DATA", "RETURN"]
