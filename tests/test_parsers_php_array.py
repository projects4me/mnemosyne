"""The PHP literal reader: the subset it reads, its line ranges, and diagnostics instead of exceptions."""

import pytest

from app.parsers.php_array import (
    PhpArray,
    PhpAssignment,
    PhpOpaque,
    PhpScalar,
    PhpValue,
    TokenType,
    parse_php,
    tokenize,
)


def only_assignment(source: str) -> PhpAssignment:
    php = parse_php(source)
    assert php.diagnostics == ()
    assert len(php.assignments) == 1
    return php.assignments[0]


def value_of(expression: str) -> PhpValue:
    return only_assignment(f"<?php\n$x['k'] = {expression};\n").value


def scalar_of(expression: str) -> object:
    value = value_of(expression)
    assert isinstance(value, PhpScalar)
    return value.value


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("'plain'", "plain"),
        (r"'it\'s \\ \n'", "it's \\ \\n"),
        (r'"tab\there\n"', "tab\there\n"),
        (r'"\x41\101\u{263A}\$x\"\q\\"', 'AA☺$x"\\q\\'),
        (r'"\u{110000}"', "\\u{110000}"),
        ('"trailing\\\\"', "trailing\\"),
        ('"price $5"', "price $5"),
        ("42", 42),
        ("1_000", 1000),
        ("-7", -7),
        ("+7", 7),
        ("0x1F", 31),
        ("0b101", 5),
        ("0o17", 15),
        ("017", 15),
        ("0", 0),
        ("1.5", 1.5),
        (".5", 0.5),
        ("1e3", 1000.0),
        ("-2.5", -2.5),
        ("true", True),
        ("FALSE", False),
        ("Null", None),
    ],
)
def test_scalars(expression: str, expected: object) -> None:
    assert scalar_of(expression) == expected


def test_arrays_in_both_syntaxes_with_keys_nesting_and_trailing_commas() -> None:
    value = value_of("array('a' => 1, 'b' => [2, 3,], 4,)")
    assert isinstance(value, PhpArray)
    assert [entry.key.value if isinstance(entry.key, PhpScalar) else None for entry in value.entries] == [
        "a",
        "b",
        None,
    ]
    nested = value.get("b")
    assert isinstance(nested, PhpArray)
    assert [entry.value for entry in nested.entries] == [PhpScalar(2, 2, 2), PhpScalar(3, 2, 2)]
    assert value.get("missing") is None
    assert isinstance(value_of("ARRAY()"), PhpArray)


def test_the_last_of_duplicate_keys_wins() -> None:
    value = value_of("['a' => 1, 'a' => 2]")
    assert isinstance(value, PhpArray)
    assert value.get("a") == PhpScalar(2, 2, 2)


def test_line_ranges_of_entries_and_arrays() -> None:
    source = "<?php\n\n$models['M'] = array(\n    'f' => array(\n        'type' => 'int',\n    ),\n);\n"
    assignment = only_assignment(source)
    assert (assignment.variable, assignment.line_start, assignment.line_end) == ("models", 3, 7)
    assert assignment.keys == (PhpScalar("M", 3, 3),)
    body = assignment.value
    assert isinstance(body, PhpArray)
    entry = body.entry("f")
    assert entry is not None
    assert (entry.line_start, entry.line_end) == (4, 6)
    assert (body.line_start, body.line_end) == (3, 7)


def test_comments_inline_html_and_other_statements_are_skipped() -> None:
    source = (
        "header\n<?php\n// line comment\n# hash comment\n/* block\ncomment */\n"
        "namespace Foo;\nif ($a) { $b = 1; }\n$x['k'] = 1; // trailing ?>\nhtml\n<?php return $x;\n"
    )
    php = parse_php(source)
    assert php.diagnostics == ()
    assert [(a.variable, a.value) for a in php.assignments] == [("x", PhpScalar(1, 9, 9))]


def test_crlf_line_endings_count_lines_like_lf() -> None:
    assignment = only_assignment("<?php\r\n$x['k'] = array(\r\n  'a' => 1,\r\n);\r\n")
    assert (assignment.line_start, assignment.line_end) == (2, 4)


def test_assignments_without_index_or_with_other_operators_are_ignored() -> None:
    php = parse_php("<?php\n$plain = 1;\n$x['k'] == 2;\n$x['a']['b'] = 3;\n")
    assert php.diagnostics == ()
    assert [len(a.keys) for a in php.assignments] == [2]


@pytest.mark.parametrize(
    "expression",
    [
        "SOME_CONSTANT",
        "\\Foo\\Bar::BAZ",
        "'a' . 'b'",
        "10 * 2",
        "strtoupper('x')",
        '"hello $name"',
        '"hello {$name}"',
        "function () { return 1; }",
        "array(1) + array(2)",
    ],
)
def test_other_expressions_become_opaque_with_a_diagnostic(expression: str) -> None:
    php = parse_php(f"<?php\n$x['k'] = array('v' => {expression}, 'next' => 1);\n")
    body = php.assignments[0].value
    assert isinstance(body, PhpArray)
    opaque = body.get("v")
    assert isinstance(opaque, PhpOpaque)
    assert opaque.source
    assert body.get("next") == PhpScalar(1, 2, 2)
    assert len(php.diagnostics) == 1
    assert "opaque" in php.diagnostics[0].message


def test_a_long_opaque_expression_is_shortened_in_the_diagnostic() -> None:
    php = parse_php("<?php\n$x['k'] = " + " . ".join(["'part'"] * 30) + ";\n")
    assert isinstance(php.assignments[0].value, PhpOpaque)
    assert php.diagnostics[0].message.endswith("...")


def test_a_non_scalar_key_is_reported() -> None:
    php = parse_php("<?php\n$x['k'] = array(FOO => 1);\n")
    messages = [d.message for d in php.diagnostics]
    assert any("array key" in message for message in messages)


@pytest.mark.parametrize(
    ("source", "fragment"),
    [
        ("", "no '<?php' open tag"),
        ("just text", "no '<?php' open tag"),
        ("<?php\n$x['k'] = 'open", "unterminated string"),
        ("<?php\n/* open", "unterminated comment"),
        ("<?php\n$x['k'] = array(1, 2", "is not closed"),
        ("<?php\n$x['k'] = array(1, 2];", "expected ')'"),
        ("<?php\n$x['k'] = array(1;", "expected ')'"),
        ("<?php\n$x['k'] = array(1 => 2 => 3);", "unexpected '=>'"),
        ("<?php\n$x['k'] = array(,);", "expected a value, found ','"),
        ("<?php\n$x['k'] =", "expected a value, found the end of the file"),
        ("<?php\n$x['k'] = 1", "expected ';'"),
        ("<?php\n$x['k'] = 1 )", "unbalanced ')'"),
        ("<?php\n$x['k' = 1;", "is not closed"),
        ("<?php\n)", "unbalanced ')'"),
        ("<?php\n$x['k'] = foo(1, 2", "inside an expression"),
    ],
)
def test_malformed_input_gives_diagnostics_not_exceptions(source: str, fragment: str) -> None:
    php = parse_php(source)
    assert any(fragment in d.message for d in php.diagnostics), php.diagnostics
    assert all(d.line >= 1 for d in php.diagnostics)


def test_a_truncated_array_keeps_what_was_read() -> None:
    php = parse_php("<?php\n$x['k'] = array(\n  'a' => 1,\n  'b' => array(\n")
    body = php.assignments[0].value
    assert isinstance(body, PhpArray)
    assert body.get("a") == PhpScalar(1, 3, 3)
    assert (body.line_start, body.line_end) == (2, 4)


def test_tokens_carry_type_value_and_lines() -> None:
    tokens, diagnostics = tokenize("<?php $v = 'a\nb' === 1.5 ?? \\N\\Name;")
    assert diagnostics == []
    assert [t.type for t in tokens] == [
        TokenType.VARIABLE,
        TokenType.PUNCT,
        TokenType.STRING,
        TokenType.PUNCT,
        TokenType.NUMBER,
        TokenType.PUNCT,
        TokenType.NAME,
        TokenType.PUNCT,
    ]
    string = tokens[2]
    assert (string.value, string.line, string.end_line) == ("a\nb", 1, 2)
    assert tokens[3].text == "==="
    assert tokens[6].value == "\\N\\Name"


def test_a_template_string_is_its_own_token() -> None:
    tokens, _ = tokenize('<?php "x $y"')
    assert [t.type for t in tokens] == [TokenType.TEMPLATE]


@pytest.mark.parametrize("opener, closer", [("[", "]"), ("array(", ")")])
def test_deep_nesting_is_a_diagnostic_not_a_recursion_error(opener: str, closer: str) -> None:
    php = parse_php("<?php\n$x['k'] = " + opener * 5000 + "1" + closer * 5000 + ";\n$x['b'] = 2;\n")
    assert any("nested deeper than" in item.message for item in php.diagnostics)
    assert [assignment.keys[0] for assignment in php.assignments] == [PhpScalar("k", 2, 2), PhpScalar("b", 3, 3)]


def test_an_unclosed_deep_nesting_does_not_raise() -> None:
    php = parse_php("<?php $x['k'] = " + "array(" * 5000)
    assert php.diagnostics


def test_a_decimal_longer_than_the_int_string_limit_becomes_a_float() -> None:
    assert scalar_of("9" * 5000) == float("inf")
