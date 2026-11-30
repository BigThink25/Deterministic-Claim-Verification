import csv
import io
import json
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any


# --- [CHANGED 1: General File & Encoding Extraction (.vtt, .csv, .json, .log)] ---
def _read_text_with_fallback(path: Path) -> str:
    raw_bytes = path.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes.decode("utf-8-sig")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="replace")


def _extract_vtt(path: Path) -> list[dict[str, Any]]:
    text = _read_text_with_fallback(path)
    lines = text.splitlines()
    records: list[dict[str, Any]] = []
    ts_pattern = re.compile(
        r"^(\d{2}:\d{2}:\d{2}\.\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}\.\d{3})(.*)$"
    )

    i = 0
    cue_counter = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line or line.startswith("WEBVTT") or line.startswith("NOTE"):
            i += 1
            continue

        cue_id_line: str | None = None
        if "-->" not in line and i + 1 < len(lines) and ts_pattern.match(lines[i + 1].strip()):
            cue_id_line = line
            i += 1
            line = lines[i].strip()

        m = ts_pattern.match(line)
        if m:
            cue_counter += 1
            start_ts, end_ts, extra = m.group(1), m.group(2), m.group(3).strip()
            i += 1
            cue_lines: list[str] = []
            while i < len(lines) and lines[i].strip() != "":
                cue_lines.append(lines[i])
                i += 1

            raw_cue_text = "\n".join(cue_lines)
            cue_num = int(cue_id_line) if cue_id_line and cue_id_line.isdigit() else cue_counter
            records.append(
                {
                    "file": path.name,
                    "row": cue_num,
                    "raw": raw_cue_text,
                    "text": raw_cue_text.strip(),
                    "start": start_ts,
                    "end": end_ts,
                    "meta": extra,
                }
            )
        else:
            i += 1

    return records


def _extract_csv(path: Path) -> list[dict[str, Any]]:
    text = _read_text_with_fallback(path)
    lines = text.splitlines()
    if not lines:
        return []

    header_idx = 0
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.upper().startswith("MARKER"):
            continue
        if any(sep in stripped for sep in (",", "\t", ";", "|")):
            header_idx = idx
            break

    sliced_text = "\n".join(lines[header_idx:])
    sample = sliced_text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(sliced_text), dialect=dialect)
    records: list[dict[str, Any]] = []
    data_lines = lines[header_idx + 1 :]

    for offset, row_dict in enumerate(reader):
        file_row_num = header_idx + 2 + offset
        raw_line = data_lines[offset] if offset < len(data_lines) else ""
        cleaned_dict = {
            (k or "").strip(): (v or "").strip() for k, v in row_dict.items() if k is not None
        }
        records.append(
            {
                "file": path.name,
                "row": file_row_num,
                "raw": raw_line,
                "fields": cleaned_dict,
                "text": " | ".join(f"{k}: {v}" for k, v in cleaned_dict.items() if v),
            }
        )

    return records


def _extract_json(path: Path) -> list[dict[str, Any]]:
    text = _read_text_with_fallback(path)
    data = json.loads(text)
    records: list[dict[str, Any]] = []

    def _walk(node: Any, path_parts: list[str]) -> None:
        if isinstance(node, list):
            for idx, item in enumerate(node):
                if isinstance(item, dict):
                    row_num = idx + 1
                    raw_item = json.dumps(item, ensure_ascii=False)
                    records.append(
                        {
                            "file": path.name,
                            "row": row_num,
                            "raw": raw_item,
                            "fields": item,
                            "text": " | ".join(
                                f"{k}: {v}" for k, v in item.items() if v is not None
                            ),
                            "json_path": ".".join(path_parts + [str(idx)]),
                        }
                    )
                else:
                    _walk(item, path_parts + [str(idx)])
        elif isinstance(node, dict):
            for k, v in node.items():
                _walk(v, path_parts + [str(k)])

    _walk(data, [])
    return records


def _extract_log_lines(path: Path) -> list[dict[str, Any]]:
    text = _read_text_with_fallback(path)
    records: list[dict[str, Any]] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        records.append(
            {
                "file": path.name,
                "row": idx,
                "raw": line,
                "fields": {"line": stripped},
                "text": stripped,
            }
        )
    return records


def extract_records(
    records_dir: str | Path, exclude_files: set[str] | None = None
) -> list[dict[str, Any]]:
    base = Path(records_dir)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError(f"Records directory not found: {records_dir}")

    excluded = {name.lower() for name in (exclude_files or set())}
    all_records: list[dict[str, Any]] = []
    for path in sorted(base.iterdir()):
        if not path.is_file() or path.name.lower() in excluded:
            continue
        suffix = path.suffix.lower()
        if suffix == ".vtt":
            all_records.extend(_extract_vtt(path))
        elif suffix == ".csv":
            all_records.extend(_extract_csv(path))
        elif suffix == ".json":
            all_records.extend(_extract_json(path))
        elif suffix == ".log":
            all_records.extend(_extract_log_lines(path))

    return all_records


# --- [CHANGED 2: General Timestamp Parsing & Conservative Clock Offset Estimation] ---
def _parse_timestamp_to_epoch_sec(
    val: Any, default_tz: timezone = timezone(timedelta(hours=-5))
) -> float | None:
    if isinstance(val, (int, float)):
        num = float(val)
        return num / 1000.0 if num > 1e11 else num

    if not isinstance(val, str):
        return None

    s = val.strip()
    if not s:
        return None

    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=default_tz)
        return dt.timestamp()
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=default_tz)
            return dt.timestamp()
        except ValueError:
            pass

    return None


def _extract_record_timestamps(rec: dict[str, Any]) -> list[float]:
    timestamps: list[float] = []
    fields = rec.get("fields")
    if isinstance(fields, dict):
        for k, v in fields.items():
            kl = str(k).lower()
            if any(w in kl for w in ("time", "ts", "logged", "date", "stamp")):
                ts = _parse_timestamp_to_epoch_sec(v)
                if ts is not None:
                    timestamps.append(ts)
    for m in re.finditer(
        r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\b",
        rec.get("raw") or "",
    ):
        ts = _parse_timestamp_to_epoch_sec(m.group(0))
        if ts is not None and ts not in timestamps:
            timestamps.append(ts)
    return timestamps


def estimate_reliable_offsets(records: list[dict[str, Any]]) -> dict[str, float]:
    by_file: dict[str, list[float]] = {}
    for rec in records:
        ts_list = _extract_record_timestamps(rec)
        if ts_list:
            by_file.setdefault(rec["file"], []).extend(ts_list)

    files = sorted(by_file.keys())
    reliable_offsets: dict[str, float] = {}
    if len(files) >= 2:
        anchor = files[0]
        reliable_offsets[anchor] = 0.0
        for other in files[1:]:
            diffs: list[float] = []
            for t1 in by_file[anchor]:
                for t2 in by_file[other]:
                    diff = t1 - t2
                    if abs(diff) <= 15.0:
                        diffs.append(diff)
            if len(diffs) >= 2:
                reliable_offsets[other] = sum(diffs) / len(diffs)
    return reliable_offsets


# --- [CHANGED 3: General Claim Parsing, Quote Extraction & Rule-Based Verification] ---
STOPWORDS = {
    "the", "a", "an", "and", "or", "to", "in", "on", "at", "of", "for", "with",
    "from", "by", "is", "are", "was", "were", "be", "been", "it", "that", "this",
    "as", "after", "before", "around", "about", "near", "into", "out", "over",
    "under", "between", "he", "she", "they", "them", "his", "her", "their", "has",
    "have", "had", "did", "does", "do", "not", "no", "so", "but", "if", "then",
    "when", "where", "who", "what", "which", "there", "here", "all", "any", "each",
}


def parse_claims(report_text: str) -> list[str]:
    claims: list[str] = []
    for raw_line in report_text.splitlines():
        line = raw_line.strip()
        if not line or line.upper().startswith("SYNTHETIC"):
            continue
        parts = re.split(r"(?<=[.!?])\s+", line)
        for part in parts:
            cleaned = part.strip()
            if len(cleaned) >= 5:
                claims.append(cleaned)
    return claims


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", text.lower())
        if len(tok) >= 2 and tok not in STOPWORDS
    }


def _extract_numbers(text: str) -> set[str]:
    return set(re.findall(r"\b\d+(?:\.\d+)?\b", text.lower()))


def _extract_hhmm_minutes(text: str) -> list[int]:
    times: list[int] = []
    for m in re.finditer(r"\b([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?\b", text):
        times.append(int(m.group(1)) * 60 + int(m.group(2)))
    return times


def _best_quote_from_raw(raw: str, keywords: list[str]) -> str | None:
    if not raw:
        return None
    if len(raw) <= 160:
        return raw
    for kw in keywords:
        if kw and kw in raw:
            idx = raw.find(kw)
            start = max(0, idx - 25)
            end = min(len(raw), idx + len(kw) + 25)
            if start > 0 and raw[start - 1] not in (" ", "\t", "\n", ","):
                sp = raw.find(" ", start, idx)
                if sp != -1:
                    start = sp + 1
            if end < len(raw) and raw[end - 1] not in (" ", "\t", "\n", ","):
                rsp = raw.rfind(" ", idx + len(kw), end)
                if rsp != -1:
                    end = rsp
            snippet = raw[start:end].strip()
            if snippet and snippet in raw:
                return snippet
    return raw[:160]


def evaluate_claim(
    claim: str,
    records: list[dict[str, Any]],
    offsets: dict[str, float] | None = None,
) -> dict[str, Any]:
    if not records:
        return {"claim": claim, "finding": "not_checkable"}

    claim_tokens = _tokenize(claim)
    if not claim_tokens:
        return {"claim": claim, "finding": "not_checkable"}

    claim_nums = _extract_numbers(claim)
    claim_times = _extract_hhmm_minutes(claim)
    offsets = offsets or {}

    best_match: dict[str, Any] | None = None
    best_score = 0.0
    any_topical_overlap = False

    for rec in records:
        rec_text = rec.get("text") or ""
        raw = rec.get("raw") or ""
        if not rec_text or not raw:
            continue

        rec_tokens = _tokenize(rec_text)
        overlap = claim_tokens & rec_tokens
        if not overlap:
            continue

        any_topical_overlap = True
        rec_nums = _extract_numbers(rec_text)
        rec_times = _extract_hhmm_minutes(rec_text)

        score = len(overlap) / max(1, len(claim_tokens))

        time_parts = {
            part
            for m in re.finditer(r"\b([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?\b", claim)
            for part in (
                m.group(1).lstrip("0") or "0",
                m.group(2).lstrip("0") or "0",
                m.group(1),
                m.group(2),
            )
        }
        non_time_claim_nums = {n for n in claim_nums if n not in time_parts}
        shared_nums = non_time_claim_nums & rec_nums if non_time_claim_nums else set()
        if shared_nums:
            score += 0.35 * (len(shared_nums) / max(1, len(non_time_claim_nums)))

        file_offset_min = offsets.get(rec.get("file", ""), 0.0) / 60.0
        close_time = bool(
            claim_times
            and rec_times
            and any(
                abs((rt + file_offset_min) - ct) <= 2.0
                for ct in claim_times
                for rt in rec_times
            )
        )
        if close_time:
            score += 0.25

        time_conflict = bool(
            claim_times and rec_times and not close_time and len(overlap) < 2
        )
        if not time_conflict and (
            (len(overlap) >= 2 and score >= 0.45)
            or (shared_nums and len(overlap) >= 1 and score >= 0.45)
        ):
            keywords = sorted(overlap | shared_nums, key=len, reverse=True)
            quote = _best_quote_from_raw(raw, keywords)
            if quote and quote in raw and score > best_score:
                best_score = score
                best_match = {
                    "claim": claim,
                    "finding": "match",
                    "cite": {"file": rec["file"], "row": rec["row"]},
                    "quote": quote,
                }

    if best_match is not None:
        return best_match

    if any_topical_overlap or claim_nums or claim_times:
        return {"claim": claim, "finding": "not_settled"}

    return {"claim": claim, "finding": "not_checkable"}


def check_claims(report_text: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    claims = parse_claims(report_text)
    offsets = estimate_reliable_offsets(records)
    results: list[dict[str, Any]] = []
    for claim in claims:
        item = evaluate_claim(claim, records, offsets)
        if item.get("finding") in ("match", "conflict"):
            cite = item.get("cite")
            quote = item.get("quote")
            matched_rec = next(
                (
                    r
                    for r in records
                    if cite
                    and r.get("file") == cite.get("file")
                    and r.get("row") == cite.get("row")
                ),
                None,
            )
            if (
                not matched_rec
                or not isinstance(quote, str)
                or quote not in (matched_rec.get("raw") or "")
            ):
                results.append({"claim": claim, "finding": "not_settled"})
                continue
        else:
            item.pop("cite", None)
            item.pop("quote", None)
        results.append(item)
    return results


# --- [CHANGED 4: CLI Main Entry Point] ---
def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: python3 plearun_cli.py REPORT RECORDS_DIR", file=sys.stderr)
        return 2

    report_path = Path(argv[1])
    records_dir = Path(argv[2])

    if not report_path.is_file():
        print(f"Report not found: {report_path}", file=sys.stderr)
        return 2

    records = extract_records(records_dir, exclude_files={report_path.name})
    report_text = report_path.read_text(encoding="utf-8-sig")
    findings = check_claims(report_text, records)

    print(json.dumps({"findings": findings}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
