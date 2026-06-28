import json
import subprocess
import sys
import tempfile
from pathlib import Path

import check


def make_data(text, encoding="utf-8"):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "data.csv"
        path.write_bytes(text.encode(encoding))
        return check.load_csv(path)


def codes(findings):
    return {finding.code for finding in findings}


def has_code(findings, code):
    return code in codes(findings)


def assert_has(text, code, required=None, key=None):
    data = make_data(text)
    findings = check.run_checks(data, required_columns=required or [], key_columns=key or [])
    assert has_code(findings, code), (code, findings)


def assert_not_has(text, code, required=None, key=None):
    data = make_data(text)
    findings = check.run_checks(data, required_columns=required or [], key_columns=key or [])
    assert not has_code(findings, code), (code, findings)


def test_empty_required_detects_and_clean_does_not():
    assert_has("id,name\n1,A\n2,\n", "EMPTY_REQUIRED", required=["name"])
    assert_not_has("id,name\n1,A\n2,B\n", "EMPTY_REQUIRED", required=["name"])


def test_dup_key_detects_and_distinguishes_from_row_duplicate():
    data = make_data("id,name\n1,A\n1,B\n")
    findings = check.run_checks(data, key_columns=["id"])
    assert has_code(findings, "DUP_KEY")
    assert not has_code(findings, "DUP_ROW")

    data2 = make_data("id,name\n1,A\n1,A\n")
    findings2 = check.run_checks(data2, key_columns=["id"])
    assert has_code(findings2, "DUP_KEY")
    assert has_code(findings2, "DUP_ROW")

    assert_not_has("id,name\n1,A\n2,B\n", "DUP_KEY", key=["id"])


def test_dup_row_detects_and_clean_does_not():
    assert_has("id,name\n1,A\n1,A\n", "DUP_ROW")
    assert_not_has("id,name\n1,A\n1,B\n", "DUP_ROW")


def test_leading_trailing_space_detects_ascii_and_fullwidth_and_clean_does_not():
    assert_has("id,name\n1, Alice\n2,Bob　\n", "LEADING_TRAILING_SPACE")
    assert_not_has("id,name\n1,Alice\n2,Bob\n", "LEADING_TRAILING_SPACE")


def test_mixed_width_detects_and_clean_does_not():
    assert_has("code\nABC123\nＡＢＣ１２３\n", "MIXED_WIDTH")
    assert_not_has("code\nABC123\nDEF456\n", "MIXED_WIDTH")


def test_company_suffix_variant_detects_and_clean_does_not():
    assert_has("company\n株式会社テスト\n(株)テスト\n㈱テスト\n", "COMPANY_SUFFIX_VARIANT")
    assert_not_has("company\n株式会社テスト\n株式会社サンプル\n", "COMPANY_SUFFIX_VARIANT")


def test_type_mismatch_date_detects_and_threshold_clean_does_not():
    bad = "date\n2024-01-01\n2024/01/02\n2024年1月3日\n2024-01-04\n2024-01-05\n2024-01-06\n2024-01-07\n2024-01-08\nnot-date\n"
    assert_has(bad, "TYPE_MISMATCH_DATE")

    under_threshold = "date\n2024-01-01\n2024-01-02\n2024-01-03\n2024-01-04\n2024-01-05\n2024-01-06\n2024-01-07\nbad-a\nbad-b\nbad-c\n"
    assert_not_has(under_threshold, "TYPE_MISMATCH_DATE")


def test_type_mismatch_number_detects_and_threshold_clean_does_not():
    bad = "amount\n1\n2\n3\n4\n5\n6\n7\n8\nNG\n"
    assert_has(bad, "TYPE_MISMATCH_NUMBER")

    under_threshold = "amount\n1\n2\n3\n4\n5\n6\n7\nNG\nbad\nwrong\n"
    assert_not_has(under_threshold, "TYPE_MISMATCH_NUMBER")


def test_code_length_uneven_detects_and_clean_does_not():
    assert_has("postal\n100-0001\n1500001\n12345678\n", "CODE_LENGTH_UNEVEN")
    assert_not_has("postal\n100-0001\n1500001\n1600002\n", "CODE_LENGTH_UNEVEN")


def test_empty_column_detects_and_clean_does_not():
    assert_has("id,unused\n1,\n2,\n", "EMPTY_COLUMN")
    assert_not_has("id,unused\n1,x\n2,\n", "EMPTY_COLUMN")


def test_blank_row_detects_and_clean_does_not():
    assert_has("id,name\n1,A\n,\n2,B\n", "BLANK_ROW")
    assert_not_has("id,name\n1,A\n2,B\n", "BLANK_ROW")


def test_encoding_auto_detection_utf8_sig_utf8_cp932():
    rows = [("utf-8-sig", "名前\n山田太郎\n", "utf-8-sig"), ("utf-8", "名前\n佐藤花子\n", "utf-8"), ("cp932", "名前\n鈴木一郎\n", "cp932")]
    for expected, text, encoding in rows:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (encoding + ".csv")
            path.write_bytes(text.encode(encoding))
            data = check.load_csv(path)
            assert data.encoding == expected
            assert data.rows[0][0]


def test_exit_code_logic_error_warn_clean():
    data_error = make_data("id,name\n1,\n")
    findings_error = check.run_checks(data_error, required_columns=["name"])
    assert check.exit_code_for(findings_error) == 1

    data_warn = make_data("id,name\n1, Alice\n")
    findings_warn = check.run_checks(data_warn)
    assert has_code(findings_warn, "LEADING_TRAILING_SPACE")
    assert check.exit_code_for(findings_warn) == 0

    data_clean = make_data("id,name\n1,Alice\n")
    findings_clean = check.run_checks(data_clean)
    assert check.exit_code_for(findings_clean) == 0


def test_main_exit_codes_and_json_output():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bad.csv"
        path.write_text("id,name\n1,\n", encoding="utf-8")
        assert check.main([str(path), "--required", "name", "--quiet"]) == 1

        clean = Path(tmp) / "clean.csv"
        clean.write_text("id,name\n1,Alice\n", encoding="utf-8")
        assert check.main([str(clean), "--quiet"]) == 0

        assert check.main([str(clean), "--required", "missing"]) == 2

        payload_path = Path(tmp) / "payload.csv"
        payload_path.write_text("id,name\n1,Alice\n", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "check.py", str(payload_path), "--json"],
            cwd=Path(__file__).parent,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0
        payload = json.loads(result.stdout)
        assert payload["summary"]["error"] == 0


def run_all():
    tests = [
        value
        for name, value in sorted(globals().items())
        if name.startswith("test_") and callable(value)
    ]
    failed = 0
    for test in tests:
        try:
            test()
            print("PASS " + test.__name__)
        except Exception as exc:
            failed += 1
            print("FAIL " + test.__name__ + ": " + repr(exc))
    if failed:
        raise SystemExit(1)
    print(str(len(tests)) + " tests passed")


if __name__ == "__main__":
    run_all()
