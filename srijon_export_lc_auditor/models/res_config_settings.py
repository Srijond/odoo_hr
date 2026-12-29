import json
import urllib.error
import urllib.parse
import urllib.request

from odoo import _, fields, models
from odoo.exceptions import UserError

from .gemini_client import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_GEMINI_TIMEOUT,
    GEMINI_API_BASE,
    _extract_response_text,
)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    export_audit_gemini_api_key = fields.Char(
        string='Gemini API Key',
        config_parameter='srijon_export_lc_auditor.gemini_api_key',
        help='Google AI Studio API key used by the Export LC / PI Document Auditor.',
    )
    export_audit_gemini_model = fields.Char(
        string='Gemini Model',
        config_parameter='srijon_export_lc_auditor.gemini_model',
        default=DEFAULT_GEMINI_MODEL,
        help='Recommended: gemini-3.5-flash-lite for fast multimodal document audits, or gemini-2.5-pro for deeper reasoning.',
    )
    export_audit_gemini_timeout = fields.Integer(
        string='API Timeout (Seconds)',
        config_parameter='srijon_export_lc_auditor.gemini_timeout',
        default=DEFAULT_GEMINI_TIMEOUT,
    )

    def action_test_gemini_connection(self):
        self.ensure_one()
        icp = self.env['ir.config_parameter'].sudo()
        api_key = (self.export_audit_gemini_api_key or icp.get_str('srijon_export_lc_auditor.gemini_api_key') or '').strip()
        if not api_key:
            raise UserError(_('Please enter a Gemini API Key before testing the connection.'))

        model = (self.export_audit_gemini_model or icp.get_str('srijon_export_lc_auditor.gemini_model') or DEFAULT_GEMINI_MODEL).strip()
        timeout = self.export_audit_gemini_timeout or icp.get_int('srijon_export_lc_auditor.gemini_timeout') or DEFAULT_GEMINI_TIMEOUT

        body = {
            'contents': [{'role': 'user', 'parts': [{'text': 'Reply strictly with JSON: {"status": "ok"}'}]}],
            'generationConfig': {
                'temperature': 0.0,
                'responseMimeType': 'application/json',
            },
        }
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
            payload = json.loads(raw)
            reply = _extract_response_text(payload)
        except urllib.error.HTTPError as err:
            err_body = err.read().decode('utf-8', errors='replace')
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gemini Connection Failed (HTTP %s)', err.code),
                    'message': err_body[:300],
                    'type': 'danger',
                    'sticky': True,
                },
            }
        except (urllib.error.URLError, json.JSONDecodeError, UserError) as err:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gemini Connection Failed'),
                    'message': str(err)[:300],
                    'type': 'danger',
                    'sticky': True,
                },
            }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Gemini Connected'),
                'message': _('Model "%(model)s" responded: %(reply)s', model=model, reply=reply[:120]),
                'type': 'success',
                'sticky': False,
            },
        }
