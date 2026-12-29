import base64
import io
import json
import logging
import mimetypes
import urllib.error
import urllib.parse
import urllib.request

from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

GEMINI_API_BASE = 'https://generativelanguage.googleapis.com/v1beta/models'
DEFAULT_GEMINI_MODEL = 'gemini-3.5-flash-lite'
DEFAULT_GEMINI_TIMEOUT = 60
SUPPORTED_INLINE_MIME_PREFIXES = ('image/',)
SUPPORTED_INLINE_MIMES = {'application/pdf', 'text/plain', 'text/csv'}
XLSX_MIMES = {
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.ms-excel',
}
MAX_XLSX_CHARS = 30000


def _detect_mimetype(attachment):
    mime = attachment.mimetype or mimetypes.guess_type(attachment.name or '')[0] or 'application/octet-stream'
    return mime.lower()


def _read_attachment_bytes(attachment):
    """Return raw bytes for an ir.attachment in Odoo 20 (uses .raw instead of removed .datas)."""
    raw = attachment.raw
    if not raw:
        return b''
    if hasattr(raw, 'content'):
        return raw.content or b''
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    return b''


def _xlsx_to_text(attachment):
    """Extract worksheet rows from an .xlsx attachment as plain CSV-like text for Gemini."""
    try:
        import openpyxl
    except ImportError:
        _logger.warning('openpyxl is not installed; skipping Excel attachment %s', attachment.name)
        return None

    content = _read_attachment_bytes(attachment)
    if not content:
        return None
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    lines = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            lines.append(f'[Sheet: {sheet_name}]')
            for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if not any(cell is not None and str(cell).strip() != '' for cell in row):
                    continue
                formatted = ' | '.join('' if cell is None else str(cell).strip() for cell in row)
                lines.append(f'Row {row_idx}: {formatted}')
    finally:
        wb.close()
    text = '\n'.join(lines)
    if len(text) > MAX_XLSX_CHARS:
        text = text[:MAX_XLSX_CHARS] + '\n... (truncated)'
    return text


def _build_attachment_parts(attachments):
    """Convert ir.attachment records into Gemini content parts."""
    parts = []
    skipped = []
    for att in attachments:
        content = _read_attachment_bytes(att)
        if not content:
            continue
        mime = _detect_mimetype(att)
        ext = (att.name or '').lower()
        if mime in XLSX_MIMES or ext.endswith('.xlsx'):
            try:
                xlsx_text = _xlsx_to_text(att)
            except Exception as err:
                _logger.warning('Failed to parse Excel attachment %s: %s', att.name, err)
                skipped.append(att.name)
                continue
            if xlsx_text:
                parts.append({'text': f'--- Attached Spreadsheet: {att.name} ({mime}) ---\n{xlsx_text}'})
            else:
                skipped.append(att.name)
        elif mime in SUPPORTED_INLINE_MIMES or mime.startswith(SUPPORTED_INLINE_MIME_PREFIXES):
            raw_b64 = base64.b64encode(content).decode('ascii')
            parts.append({'text': f'--- Attached Document: {att.name} ({mime}) ---'})
            parts.append({
                'inline_data': {
                    'mime_type': mime,
                    'data': raw_b64,
                },
            })
        else:
            skipped.append(att.name)
    if skipped:
        _logger.info('Skipping unsupported Gemini attachment types: %s', ', '.join(skipped))
    return parts


def _extract_response_text(payload):
    candidates = payload.get('candidates') or []
    if not candidates:
        raise UserError(_('Gemini returned no candidates. Response: %s', json.dumps(payload)[:500]))
    content = candidates[0].get('content') or {}
    parts = content.get('parts') or []
    text = ''.join(part.get('text', '') for part in parts if isinstance(part, dict)).strip()
    if not text:
        finish_reason = candidates[0].get('finishReason')
        raise UserError(_('Gemini returned an empty response (finishReason=%s).', finish_reason))
    return text


def call_gemini_json(env, system_instruction, prompt_text, attachments=None, temperature=0.1):
    """Call Google Gemini generateContent API and parse a strict JSON object response."""
    icp = env['ir.config_parameter'].sudo()
    api_key = (icp.get_str('srijon_export_lc_auditor.gemini_api_key') or '').strip()
    if not api_key:
        raise UserError(_(
            'Gemini API Key is not configured. Go to Import & Export LC -> Configuration -> Settings '
            'and enter your Gemini API Key.'
        ))

    model = (icp.get_str('srijon_export_lc_auditor.gemini_model') or DEFAULT_GEMINI_MODEL).strip()
    timeout = icp.get_int('srijon_export_lc_auditor.gemini_timeout') or DEFAULT_GEMINI_TIMEOUT

    user_parts = [{'text': prompt_text}]
    if attachments:
        user_parts.extend(_build_attachment_parts(attachments))

    body = {
        'contents': [{'role': 'user', 'parts': user_parts}],
        'generationConfig': {
            'temperature': temperature,
            'responseMimeType': 'application/json',
        },
    }
    if system_instruction:
        body['system_instruction'] = {'parts': [{'text': system_instruction}]}

    encoded_model = urllib.parse.quote(model, safe='-.')
    url = f'{GEMINI_API_BASE}/{encoded_model}:generateContent?key={urllib.parse.quote(api_key, safe="")}'
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8')
    except urllib.error.HTTPError as err:
        err_body = err.read().decode('utf-8', errors='replace')
        _logger.warning('Gemini HTTP %s error: %s', err.code, err_body[:1000])
        raise UserError(_('Gemini API error (HTTP %s): %s', err.code, err_body[:400])) from err
    except urllib.error.URLError as err:
        raise UserError(_('Could not reach Gemini API: %s', err.reason)) from err

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as err:
        raise UserError(_('Invalid JSON envelope from Gemini API: %s', raw[:400])) from err

    text = _extract_response_text(payload)
    try:
        return json.loads(text)
    except json.JSONDecodeError as err:
        _logger.warning('Gemini returned non-JSON text despite responseMimeType: %s', text[:1000])
        raise UserError(_('Gemini returned invalid JSON content: %s', text[:400])) from err
