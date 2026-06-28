import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict, namedtuple
from pathlib import Path


TYPE_THRESHOLD = 0.8
CODE_LIKE_THRESHOLD = 0.8
MAX_CONSOLE_ITEMS = 5
ALLOWED_ENCODINGS = ("utf-8-sig", "utf-8", "cp932")

DATE_PATTERNS = (
    re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$"),
    re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$"),
    re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日$"),
)
NUMBER_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
POSTAL_RE = re.compile(r"^\d{3}-?\d{4}$")
PHONE_RE = re.compile(r"^[\d\-()（）+\s]{10,}$")
COMPANY_SUFFIX_RE = re.compile(r"株式会社|\(株\)|（株）|㈱")
ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")

Finding = namedtuple("Finding", "level code row column message sample")
CsvData = namedtuple("CsvData", "path encoding header rows row_numbers")


def make_finding(level, code, row, column, message, sample=""):
    return Finding(level, code, row, column, message, sample)


def finding_to_dict(finding):
    return {
        "level": finding.level,
        "code": finding.code,
        "row": finding.row,
        "column": finding.column,
        "message": finding.message,
        "sample": finding.sample,
    }


def split_columns(value):
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def decode_bytes(raw, encoding=None):
    if encoding:
        encodings = (encoding,)
    elif raw.startswith(b"\xef\xbb\xbf"):
        encodings = ("utf-8-sig", "utf-8", "cp932")
    else:
        encodings = ("utf-8", "cp932")
    last_error = None
    for enc in encodings:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error:
        raise UnicodeDecodeError(
            last_error.encoding,
            last_error.object,
            last_error.start,
            last_error.end,
            "could not decode as " + ", ".join(encodings),
        )
    raise ValueError("encoding is empty")


def load_csv(path, encoding=None):
    csv_path = Path(path)
    raw = csv_path.read_bytes()
    text, detected = decode_bytes(raw, encoding)
    reader = csv.reader(text.splitlines())
    records = list(reader)
    if not records:
        raise ValueError("CSV is empty")

    header = records[0]
    width = len(header)
    rows = []
    row_numbers = []
    for offset, record in enumerate(records[1:], start=2):
        if len(record) < width:
            record = record + [""] * (width - len(record))
        elif len(record) > width:
            record = record[:width]
        rows.append(record)
        row_numbers.append(offset)
    return CsvData(str(csv_path), detected, header, rows, row_numbers)


def strip_outer_spaces(value):
    return value.strip(" \t\r\n\u3000")


def is_empty(value):
    return strip_outer_spaces(value) == ""


def non_empty_values(rows, index):
    return [row[index] for row in rows if not is_empty(row[index])]


def ratio(values, predicate):
    if not values:
        return 0.0
    matched = 0
    for value in values:
        if predicate(strip_outer_spaces(value)):
            matched += 1
    return matched / len(values)


def is_date_value(value):
    return any(pattern.match(value) for pattern in DATE_PATTERNS)


def is_number_value(value):
    return bool(NUMBER_RE.match(value))


def digits_only(value):
    return re.sub(r"\D", "", value)


def is_postal_like(column, values):
    if "郵便" in column or "〒" in column:
        return True
    return ratio(values, lambda value: bool(POSTAL_RE.match(value))) >= CODE_LIKE_THRESHOLD


def is_phone_like(column, values):
    upper = column.upper()
    if "電話" in column or "TEL" in upper:
        return True
    return ratio(values, lambda value: bool(PHONE_RE.match(value))) >= CODE_LIKE_THRESHOLD


def is_fixed_code_like(column, values):
    if is_postal_like(column, values) or is_phone_like(column, values):
        return True
    if not values:
        return False
    digitish = ratio(values, lambda value: bool(re.match(r"^[A-Za-z0-9\-]+$", value)))
    return digitish >= CODE_LIKE_THRESHOLD


def detect_encoding(data):
    message = "detected encoding: " + data.encoding
    if data.encoding == "cp932":
        message += " (read as Shift-JIS)"
    return [make_finding("INFO", "ENCODING", None, None, message, data.encoding)]


def detect_empty_required(data, required_columns):
    findings = []
    index_by_name = {name: i for i, name in enumerate(data.header)}
    for column in required_columns:
        index = index_by_name[column]
        for row, row_number in zip(data.rows, data.row_numbers):
            if is_empty(row[index]):
                findings.append(
                    make_finding("ERROR", "EMPTY_REQUIRED", row_number, column, "required column is empty", "")
                )
    return findings


def detect_dup_key(data, key_columns):
    if not key_columns:
        return []
    index_by_name = {name: i for i, name in enumerate(data.header)}
    indexes = [index_by_name[column] for column in key_columns]
    seen = defaultdict(list)
    for row, row_number in zip(data.rows, data.row_numbers):
        key = tuple(row[index] for index in indexes)
        seen[key].append(row_number)

    findings = []
    for key, row_numbers in seen.items():
        if len(row_numbers) > 1:
            sample = ", ".join(str(part) for part in key)
            message = "duplicate key at rows " + ", ".join(str(number) for number in row_numbers)
            findings.append(make_finding("ERROR", "DUP_KEY", row_numbers[0], ",".join(key_columns), message, sample))
    return findings


def detect_dup_row(data):
    seen = defaultdict(list)
    for row, row_number in zip(data.rows, data.row_numbers):
        seen[tuple(row)].append(row_number)
    findings = []
    for row_values, row_numbers in seen.items():
        if len(row_numbers) > 1:
            message = "duplicate row at rows " + ", ".join(str(number) for number in row_numbers)
            findings.append(make_finding("WARN", "DUP_ROW", row_numbers[0], None, message, ",".join(row_values)))
    return findings


def detect_leading_trailing_space(data):
    findings = []
    for row, row_number in zip(data.rows, data.row_numbers):
        for index, value in enumerate(row):
            if value and value != strip_outer_spaces(value):
                findings.append(
                    make_finding(
                        "WARN",
                        "LEADING_TRAILING_SPACE",
                        row_number,
                        data.header[index],
                        "cell has leading or trailing spaces",
                        value,
                    )
                )
    return findings


def contains_alnum_after_nfkc(value):
    return bool(ASCII_ALNUM_RE.search(unicodedata.normalize("NFKC", value)))


def detect_mixed_width(data):
    findings = []
    for index, column in enumerate(data.header):
        values = non_empty_values(data.rows, index)
        narrow = []
        wide = []
        for value in values:
            normalized = unicodedata.normalize("NFKC", value)
            if not contains_alnum_after_nfkc(value):
                continue
            if normalized != value:
                wide.append(value)
            else:
                narrow.append(value)
        if narrow and wide:
            message = "full-width and half-width alphanumeric values are mixed"
            sample = narrow[0] + " / " + wide[0]
            findings.append(make_finding("WARN", "MIXED_WIDTH", None, column, message, sample))
    return findings


def company_suffix_kinds(value):
    return set(COMPANY_SUFFIX_RE.findall(value))


def detect_company_suffix_variant(data):
    findings = []
    for index, column in enumerate(data.header):
        counter = Counter()
        for value in non_empty_values(data.rows, index):
            for kind in company_suffix_kinds(value):
                counter[kind] += 1
        if len(counter) > 1:
            kinds = "/".join(sorted(counter.keys()))
            count = sum(counter.values())
            message = "company suffix variants are mixed: " + kinds + " (" + str(count) + " cells)"
            findings.append(make_finding("WARN", "COMPANY_SUFFIX_VARIANT", None, column, message, ""))
    return findings


def detect_type_mismatch_date(data):
    findings = []
    for index, column in enumerate(data.header):
        values = non_empty_values(data.rows, index)
        if values and ratio(values, is_date_value) >= TYPE_THRESHOLD:
            for row, row_number in zip(data.rows, data.row_numbers):
                value = strip_outer_spaces(row[index])
                if value and not is_date_value(value):
                    findings.append(
                        make_finding(
                            "WARN",
                            "TYPE_MISMATCH_DATE",
                            row_number,
                            column,
                            "non-date value in date-like column",
                            row[index],
                        )
                    )
    return findings


def detect_type_mismatch_number(data):
    findings = []
    for index, column in enumerate(data.header):
        values = non_empty_values(data.rows, index)
        if values and ratio(values, is_number_value) >= TYPE_THRESHOLD:
            for row, row_number in zip(data.rows, data.row_numbers):
                value = strip_outer_spaces(row[index])
                if value and not is_number_value(value):
                    findings.append(
                        make_finding(
                            "WARN",
                            "TYPE_MISMATCH_NUMBER",
                            row_number,
                            column,
                            "non-number value in number-like column",
                            row[index],
                        )
                    )
    return findings


def detect_code_length_uneven(data):
    findings = []
    for index, column in enumerate(data.header):
        values = non_empty_values(data.rows, index)
        if not values or not is_fixed_code_like(column, values):
            continue
        if ratio(values, is_number_value) >= TYPE_THRESHOLD:
            continue
        if ratio(values, is_date_value) >= TYPE_THRESHOLD:
            continue
        lengths = Counter(len(digits_only(value)) for value in values if digits_only(value))
        if len(lengths) > 1:
            breakdown = ", ".join(str(length) + "digits x" + str(lengths[length]) for length in sorted(lengths))
            message = "digit lengths are uneven: " + breakdown
            findings.append(make_finding("WARN", "CODE_LENGTH_UNEVEN", None, column, message, ""))
    return findings


def detect_empty_column(data):
    findings = []
    for index, column in enumerate(data.header):
        if data.rows and all(is_empty(row[index]) for row in data.rows):
            findings.append(make_finding("INFO", "EMPTY_COLUMN", None, column, "column is empty in all rows", ""))
    return findings


def detect_blank_row(data):
    findings = []
    for row, row_number in zip(data.rows, data.row_numbers):
        if all(is_empty(value) for value in row):
            findings.append(make_finding("INFO", "BLANK_ROW", row_number, None, "row is blank", ""))
    return findings


def run_checks(data, required_columns=None, key_columns=None):
    required_columns = required_columns or []
    key_columns = key_columns or []
    findings = []
    findings.extend(detect_encoding(data))
    findings.extend(detect_empty_required(data, required_columns))
    findings.extend(detect_dup_key(data, key_columns))
    findings.extend(detect_dup_row(data))
    findings.extend(detect_leading_trailing_space(data))
    findings.extend(detect_mixed_width(data))
    findings.extend(detect_company_suffix_variant(data))
    findings.extend(detect_type_mismatch_date(data))
    findings.extend(detect_type_mismatch_number(data))
    findings.extend(detect_code_length_uneven(data))
    findings.extend(detect_empty_column(data))
    findings.extend(detect_blank_row(data))
    return findings


def summarize(findings):
    summary = {"ERROR": 0, "WARN": 0, "INFO": 0}
    for finding in findings:
        summary[finding.level] += 1
    return summary


def exit_code_for(findings):
    return 1 if any(finding.level == "ERROR" for finding in findings) else 0


def validate_columns(data, columns, option_name):
    missing = [column for column in columns if column not in data.header]
    if missing:
        raise ValueError(option_name + " column not found: " + ", ".join(missing))


def result_payload(data, findings):
    summary = summarize(findings)
    return {
        "file": data.path,
        "encoding": data.encoding,
        "rows": len(data.rows),
        "columns": len(data.header),
        "summary": {"error": summary["ERROR"], "warn": summary["WARN"], "info": summary["INFO"]},
        "findings": [finding_to_dict(finding) for finding in findings],
    }


def format_console(data, findings, quiet=False):
    lines = []
    lines.append(
        "master-checker: "
        + Path(data.path).name
        + " ("
        + data.encoding
        + " / "
        + str(len(data.rows))
        + " rows / "
        + str(len(data.header))
        + " columns)"
    )
    lines.append("")

    visible = [finding for finding in findings if not (quiet and finding.level == "INFO")]
    grouped = defaultdict(list)
    for finding in visible:
        grouped[(finding.level, finding.code, finding.column)].append(finding)

    order = {"ERROR": 0, "WARN": 1, "INFO": 2}
    for key in sorted(grouped.keys(), key=lambda item: (order[item[0]], item[1], item[2] or "")):
        items = grouped[key]
        level, code, column = key
        title = "[" + level + "] " + code + ": " + str(len(items))
        if column:
            title += " (" + column + ")"
        lines.append(title)
        for finding in items[:MAX_CONSOLE_ITEMS]:
            where = ""
            if finding.row is not None:
                where += str(finding.row) + " row"
            if finding.column:
                where += (" / " if where else "") + finding.column
            prefix = "  - " + (where + ": " if where else "")
            sample = " sample=" + repr(finding.sample) if finding.sample else ""
            lines.append(prefix + finding.message + sample)
        if len(items) > MAX_CONSOLE_ITEMS:
            lines.append("  - ... " + str(len(items) - MAX_CONSOLE_ITEMS) + " more")
        lines.append("")

    summary = summarize(findings)
    lines.append("Summary: ERROR " + str(summary["ERROR"]) + " / WARN " + str(summary["WARN"]) + " / INFO " + str(summary["INFO"]))
    if summary["ERROR"]:
        lines.append("Result: Resolve ERROR before automation (exit=1)")
    else:
        lines.append("Result: No ERROR detected (exit=0)")
    return "\n".join(lines)


def format_markdown_report(data, findings):
    lines = [
        "# master-checker report",
        "",
        "- file: `" + data.path + "`",
        "- encoding: `" + data.encoding + "`",
        "- rows: " + str(len(data.rows)),
        "- columns: " + str(len(data.header)),
        "",
        "## Summary",
        "",
    ]
    summary = summarize(findings)
    lines.append("| level | count |")
    lines.append("|---|---:|")
    for level in ("ERROR", "WARN", "INFO"):
        lines.append("| " + level + " | " + str(summary[level]) + " |")
    lines.extend(["", "## Findings", "", "| level | code | row | column | message | sample |", "|---|---|---:|---|---|---|"])
    for finding in findings:
        row = "" if finding.row is None else str(finding.row)
        column = "" if finding.column is None else finding.column
        lines.append(
            "| "
            + " | ".join(
                [
                    finding.level,
                    finding.code,
                    row,
                    column.replace("|", "\\|"),
                    finding.message.replace("|", "\\|"),
                    str(finding.sample).replace("|", "\\|"),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Detect master CSV issues before automation.")
    parser.add_argument("csv_path")
    parser.add_argument("--key", default="", help="comma-separated key columns")
    parser.add_argument("--required", default="", help="comma-separated required columns")
    parser.add_argument("--encoding", default=None, help="explicit input encoding")
    parser.add_argument("--json", action="store_true", help="print JSON result")
    parser.add_argument("--report", default=None, help="write Markdown report")
    parser.add_argument("--quiet", action="store_true", help="hide INFO in console output")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        data = load_csv(args.csv_path, args.encoding)
        key_columns = split_columns(args.key)
        required_columns = split_columns(args.required)
        validate_columns(data, key_columns, "--key")
        validate_columns(data, required_columns, "--required")
        findings = run_checks(data, required_columns=required_columns, key_columns=key_columns)
        if args.report:
            Path(args.report).write_text(format_markdown_report(data, findings), encoding="utf-8")
        if args.json:
            print(json.dumps(result_payload(data, findings), ensure_ascii=False, indent=2))
        else:
            print(format_console(data, findings, quiet=args.quiet))
        return exit_code_for(findings)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
        print("[ERROR] " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
