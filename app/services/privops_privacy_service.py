import base64
import hashlib
import io
import json
import os
import re
import shutil
import uuid
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from flask import current_app
from PIL import Image, ImageDraw
import pytesseract
from app.extensions import db
from app.models import PrivopsTestReport, AccessLog
from app.services.privops_service import log_access


EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s-]?)?\b\d{10}\b|\b\d{3,5}[-\s]\d{6,8}\b")
PAT_ID_RE = re.compile(r"\b(?:CAL-PAT-\d+|PAT-[A-Za-z0-9-]+|CAL-DEV-\d+)\b", re.IGNORECASE)
DOB_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b")
LABELED_NAME_RE = re.compile(r"(?im)^\s*(?:full\s*name|name)\s*:\s*([A-Za-z][A-Za-z\s.'-]{1,60})$")
LABELED_ADDR_RE = re.compile(r"(?im)^\s*(?:home\s*address|address)\s*:\s*(.+)$")

DEFAULT_SYNTHETIC_SAMPLE = {
    "full_name": "Rahul Sharma",
    "phone_number": "9876543210",
    "email": "rahul@example.com",
    "home_address": "Bengaluru, Karnataka",
    "patient_code": "CAL-PAT-1001",
    "date_of_birth": "1991-07-14",
    "custom_text": "Name: Rahul Sharma\nPhone: 9876543210\nEmail: rahul@example.com\nAddress: Bengaluru, Karnataka\nPatient ID: CAL-PAT-1001",
}


def _get_aes_key() -> bytes:
    """
    Obtain a 32-byte (256-bit) backend key for AES-256-GCM.
    Never exposed to frontend JS or persisted in source code.
    """
    env_key = os.environ.get("PRIVOPS_AES_KEY", "").strip()
    if env_key:
        try:
            raw = base64.b64decode(env_key)
            if len(raw) == 32:
                return raw
        except Exception:
            pass
        if len(env_key) == 64:
            try:
                return bytes.fromhex(env_key)
            except ValueError:
                pass
        return hashlib.sha256(env_key.encode("utf-8")).digest()

    secret = str(current_app.config.get("SECRET_KEY", "calleton-fallback")).encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"calleton-privops-aes256gcm-salt",
        info=b"privops-lab-and-record-protection",
    )
    return hkdf.derive(secret)


def encrypt_aes256_gcm_bytes(raw_bytes: bytes, aad: bytes = b"CALLETON-PRIVOPS") -> bytes:
    nonce = os.urandom(12)
    aesgcm = AESGCM(_get_aes_key())
    ct = aesgcm.encrypt(nonce, raw_bytes, aad)
    return nonce + ct


def decrypt_aes256_gcm_bytes(blob: bytes, aad: bytes = b"CALLETON-PRIVOPS") -> bytes:
    if not blob or len(blob) < 28:
        raise ValueError("Invalid encrypted payload.")
    nonce, ct = blob[:12], blob[12:]
    aesgcm = AESGCM(_get_aes_key())
    return aesgcm.decrypt(nonce, ct, aad)


def encrypt_text_aes256_gcm(plaintext: str) -> str:
    blob = encrypt_aes256_gcm_bytes(plaintext.encode("utf-8"))
    return "AES256GCM:" + base64.b64encode(blob).decode("ascii")


def decrypt_text_aes256_gcm(token: str) -> str:
    if not token or not token.startswith("AES256GCM:"):
        raise ValueError("Unsupported ciphertext format.")
    blob = base64.b64decode(token.split("AES256GCM:", 1)[1])
    return decrypt_aes256_gcm_bytes(blob).decode("utf-8")


def _mask_phone(val: str) -> str:
    digits = re.sub(r"\D", "", val)
    if len(digits) >= 4:
        return digits[:2] + ("X" * (len(digits) - 4)) + digits[-2:]
    return "X" * len(val)


def _mask_email(val: str) -> str:
    local, _, domain = val.partition("@")
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _mask_name(val: str) -> str:
    parts = val.strip().split()
    return " ".join(p[0] + ("*" * max(3, len(p) - 1)) if p else "" for p in parts)


def _mask_id(val: str) -> str:
    if "-" in val:
        head, _, tail = val.rpartition("-")
        return f"{head}-{'*' * max(4, len(tail))}"
    return val[:2] + "*" * max(4, len(val) - 2)


def detect_and_mask_pii(structured: dict, free_text: str = "") -> dict:
    """
    Detect sensitive PII entities from structured fields & free text, classify risk,
    and generate masked output (distinct from AES-256-GCM encryption).
    """
    chunks = []
    for label, key in [
        ("Name", "full_name"),
        ("Phone", "phone_number"),
        ("Email", "email"),
        ("Address", "home_address"),
        ("Patient ID", "patient_code"),
        ("DOB", "date_of_birth"),
    ]:
        val = (structured.get(key) or "").strip()
        if val:
            chunks.append(f"{label}: {val}")
    if free_text and free_text.strip():
        chunks.append(free_text.strip())
    combined = "\n".join(chunks)

    detected = []
    seen = set()

    def _add(ftype: str, val: str):
        norm = f"{ftype}:{val.strip()}"
        if val.strip() and norm not in seen:
            seen.add(norm)
            detected.append({"field_type": ftype, "detected_value": val.strip()})

    # Structured explicit fields
    if (structured.get("full_name") or "").strip():
        _add("full_name", structured["full_name"])
    if (structured.get("home_address") or "").strip():
        _add("home_address", structured["home_address"])

    # Pattern detection over combined text
    for m in EMAIL_RE.findall(combined):
        _add("email", m)
    for m in PHONE_RE.findall(combined):
        _add("phone_number", m)
    for m in PAT_ID_RE.findall(combined):
        _add("patient_id", m)
    for m in DOB_RE.findall(combined):
        _add("date_of_birth", m)
    for m in LABELED_NAME_RE.findall(combined):
        _add("full_name", m)
    for m in LABELED_ADDR_RE.findall(combined):
        _add("home_address", m)

    # Build masked string (irreversible display masking)
    masked = combined
    for item in detected:
        val = item["detected_value"]
        ftype = item["field_type"]
        if ftype == "phone_number":
            masked = masked.replace(val, _mask_phone(val))
        elif ftype == "email":
            masked = masked.replace(val, _mask_email(val))
        elif ftype == "full_name":
            masked = masked.replace(val, _mask_name(val))
        elif ftype == "patient_id":
            masked = masked.replace(val, _mask_id(val))
        elif ftype == "home_address":
            masked = masked.replace(val, "[MASKED ADDRESS]")
        elif ftype == "date_of_birth":
            masked = masked.replace(val, "****-**-XX")

    cnt = len(detected)
    has_id_or_contact = any(d["field_type"] in ("phone_number", "email", "patient_id", "home_address") for d in detected)
    if cnt >= 3 or (cnt >= 2 and has_id_or_contact):
        risk = "HIGH"
    elif cnt >= 1:
        risk = "MODERATE"
    else:
        risk = "LOW"

    return {
        "original_text": combined,
        "detected_fields": detected,
        "detected_count": cnt,
        "risk_level": risk,
        "masked_text": masked,
    }


def run_text_privacy_lab(user, structured: dict, free_text: str, mode: str) -> tuple[PrivopsTestReport, dict]:
    """Execute Detection + Masking and/or AES-256-GCM Encryption without leaking keys or logging raw PII."""
    analysis = detect_and_mask_pii(structured, free_text)
    report_uid = f"PRIV-TXT-{uuid.uuid4().hex[:8].upper()}"

    ciphertext = None
    enc_status = "Not Encrypted (Masking Only)"
    method = "PII Detection + Pattern Masking"
    if mode == "encrypt":
        ciphertext = encrypt_text_aes256_gcm(analysis["original_text"])
        enc_status = "Encrypted (AES-256-GCM Authenticated)"
        method = "PII Detection + Masking + AES-256-GCM Encryption"

    report = PrivopsTestReport(
        report_uid=report_uid,
        user_id=user.id if user else None,
        input_type="text",
        detected_fields_json=json.dumps([{"field_type": d["field_type"]} for d in analysis["detected_fields"]]),
        detected_count=analysis["detected_count"],
        risk_level=analysis["risk_level"],
        protection_method=method,
        masked_preview=analysis["masked_text"][:500],
        ciphertext_b64=ciphertext,
        encryption_status=enc_status,
        is_temporary=True,
    )
    db.session.add(report)
    db.session.commit()

    log_access(
        user,
        action="privops_manual_text_test",
        resource=f"report:{report_uid}",
        status="allowed",
        details=f"mode={mode}, detected={analysis['detected_count']}, risk={analysis['risk_level']}",
    )
    return report, analysis


def _tmp_dir_for(report_uid: str) -> str:
    base = os.path.join(current_app.instance_path, "privops_tmp", report_uid)
    os.makedirs(base, exist_ok=True)
    return base


def process_photo_privacy_lab(
    user,
    file_bytes: bytes,
    manual_region: dict | None = None,
    regions: list[dict] | None = None,
) -> PrivopsTestReport:
    """
    Analyze uploaded image for visible text/PII via Tesseract OCR when installed,
    generate a non-destructive redacted PNG copy across OCR + user-selected regions,
    and encrypt original bytes using AES-256-GCM.
    """
    img = Image.open(io.BytesIO(file_bytes))
    img_rgb = img.convert("RGB")
    width, height = img_rgb.size

    report_uid = f"PRIV-IMG-{uuid.uuid4().hex[:8].upper()}"
    folder = _tmp_dir_for(report_uid)
    orig_path = os.path.join(folder, "original.png")
    redacted_path = os.path.join(folder, "redacted.png")
    enc_path = os.path.join(folder, "encrypted.bin")

    # Save untouched original image copy cleanly
    img_rgb.save(orig_path, format="PNG")

    detected_boxes = []
    detected_items = []
    ocr_words = []
    tesseract_bin = shutil.which("tesseract")

    if tesseract_bin:
        try:
            ocr_data = pytesseract.image_to_data(img_rgb, output_type=pytesseract.Output.DICT)
            for i, word in enumerate(ocr_data.get("text", [])):
                txt = (word or "").strip()
                if not txt:
                    continue
                ocr_words.append(txt)
                is_pii = bool(EMAIL_RE.search(txt) or PHONE_RE.search(txt) or PAT_ID_RE.search(txt) or DOB_RE.search(txt))
                if is_pii:
                    x = int(ocr_data["left"][i])
                    y = int(ocr_data["top"][i])
                    w = int(ocr_data["width"][i])
                    h = int(ocr_data["height"][i])
                    detected_boxes.append((x, y, x + w, y + h))
                    detected_items.append({"field_type": "ocr_pii_text", "box": [x, y, w, h]})
            ocr_status = f"Tesseract OCR active ({tesseract_bin}): {len(ocr_words)} token(s) scanned, {len(detected_items)} PII box(es)."
        except Exception as exc:
            ocr_status = f"OCR scan failed: {exc}"
    else:
        ocr_status = "OCR dependency missing: Tesseract binary not installed on host OS. Interactive region redaction & AES-256-GCM encryption active."

    # Process all user-selected redaction regions
    all_regions = list(regions or [])
    if manual_region and all(k in manual_region for k in ("x", "y", "w", "h")):
        all_regions.append(manual_region)

    for reg in all_regions:
        if not isinstance(reg, dict) or not all(k in reg for k in ("x", "y", "w", "h")):
            continue
        try:
            rx = max(0, min(width - 1, int(float(reg["x"]))))
            ry = max(0, min(height - 1, int(float(reg["y"]))))
            rw = max(5, min(width - rx, int(float(reg["w"]))))
            rh = max(5, min(height - ry, int(float(reg["h"]))))
            detected_boxes.append((rx, ry, rx + rw, ry + rh))
            detected_items.append({"field_type": "selected_redaction_region", "box": [rx, ry, rw, rh]})
        except (TypeError, ValueError):
            continue

    # Always create a redacted output copy without altering original.png
    redacted_img = img_rgb.copy()
    draw = ImageDraw.Draw(redacted_img)
    for (x1, y1, x2, y2) in detected_boxes:
        draw.rectangle([x1, y1, x2, y2], fill=(10, 15, 25))
    redacted_img.save(redacted_path, format="PNG")

    # Encrypt original PNG bytes with AES-256-GCM
    with open(orig_path, "rb") as f:
        orig_bytes = f.read()
    enc_blob = encrypt_aes256_gcm_bytes(orig_bytes, aad=report_uid.encode("utf-8"))
    with open(enc_path, "wb") as f:
        f.write(enc_blob)

    # Confirm encrypted blob cannot be opened as a normal image
    cannot_view_raw = False
    try:
        Image.open(io.BytesIO(enc_blob)).verify()
    except Exception:
        cannot_view_raw = True

    risk = "HIGH" if len(detected_items) > 0 else "MODERATE"
    enc_label = "Encrypted (AES-256-GCM; raw file non-viewable)" if cannot_view_raw else "Encrypted (AES-256-GCM)"

    report = PrivopsTestReport(
        report_uid=report_uid,
        user_id=user.id if user else None,
        input_type="photo",
        detected_fields_json=json.dumps(detected_items),
        detected_count=len(detected_items),
        risk_level=risk,
        protection_method="Image Region Redaction + AES-256-GCM File Encryption",
        masked_preview=f"Original {width}x{height}px untouched; {len(detected_boxes)} region(s) redacted in copy.",
        original_image_path=orig_path,
        redacted_image_path=redacted_path,
        encrypted_file_path=enc_path,
        encryption_status=enc_label,
        ocr_status=ocr_status,
        is_temporary=True,
    )
    db.session.add(report)
    db.session.commit()

    log_access(
        user,
        action="privops_photo_privacy_test",
        resource=f"photo:{report_uid}",
        status="allowed",
        details=f"redacted_regions={len(detected_boxes)}, encrypted={cannot_view_raw}",
    )
    return report


def clear_temporary_privops_data(user) -> dict:
    """Remove temporary PRIVOPS lab DB rows and temp files without touching real patient records."""
    reports = PrivopsTestReport.query.filter_by(is_temporary=True).all()
    count = len(reports)
    tmp_root = os.path.join(current_app.instance_path, "privops_tmp")
    if os.path.isdir(tmp_root):
        shutil.rmtree(tmp_root, ignore_errors=True)
    PrivopsTestReport.query.filter_by(is_temporary=True).delete(synchronize_session=False)
    db.session.commit()
    log_access(user, action="privops_clear_temp_data", resource="privops_lab", status="allowed", details=f"removed={count}")
    return {"cleared_reports": count}

