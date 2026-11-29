import pytest

from neon.voice.response_formatter import DETAILS, format_spoken_response


@pytest.mark.parametrize(("answer", "spoken"), [
    ("**Battery:** 85%\n**RAM:** 6.4 GB available", "Battery: 85 percent. RAM: 6.4 GB available"),
    ("# Status\n- CPU: 12.5%\n- Available: 2 GB", "Status. CPU: 12.5 percent. Available: 2 GB"),
    ("बैटरी ८५% है। RAM 6.4 GB है।", "बैटरी ८५ percent है। RAM 6.4 GB है।"),
    ("Mere laptop mein 6.4 GB RAM available hai.", "Mere laptop mein 6.4 GB RAM available hai."),
    ("Run `echo 85% && C++` only after review.", "Run echo 85% && C++ only after review."),
    ("~~~python\nprint('private code')\n~~~", DETAILS),
    ("\n🎉\n---", ""),
    ("Read [the docs](https://example.invalid/path).", f"Read the docs. {DETAILS}"),
    ("CPU 12.5%. https://example.invalid/private", f"CPU 12.5 percent. {DETAILS}"),
])
def test_speech_format_preserves_values_and_language(answer, spoken):
    assert format_spoken_response(answer, 600) == spoken


def test_length_cut_preserves_complete_sentences_and_warns_of_omissions():
    text = "Battery is 85%. " + "The number is " + "9" * 100 + "."
    assert format_spoken_response(text, 80) == f"Battery is 85 percent. {DETAILS}"


def test_long_single_unicode_sentence_is_not_split():
    text = "नमस्ते " * 30
    assert format_spoken_response(text, 80) == DETAILS


def test_code_omission_keeps_surrounding_safety_warning():
    text = "Warning: This deletes files.\n```shell\nrm file\n```\nBack up the directory first."
    assert format_spoken_response(text, 600) == f"Warning: This deletes files. Back up the directory first. {DETAILS}"


def test_reply_is_not_spoken_without_an_omitted_warning():
    answer = "Proceed with your planned change. Warning: " + "critical details " * 15
    assert format_spoken_response(answer, 80) == "Important details and warnings are in the terminal."
