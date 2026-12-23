import json

from odoo import http
from odoo.http import request

MAX_PUNCHES = 5000


class SrijonAttendancePunchController(http.Controller):

    @http.route('/srijon/attendance/punch', type='http', auth='public', methods=['POST'], csrf=False, save_session=False)
    def receive_punches(self, **_kwargs):
        """Receive punches from a device reader or gateway.

        Header ``X-Device-Token``: token of the device record.
        Body: ``{"punches": [{"card_id": "10245", "time": "2026-11-02 07:52:00"}]}``, time in the
        device's local time zone. Safe to resend: duplicates are ignored.
        """
        # Read the body before answering, otherwise the connection is reset and the device never sees the error.
        body = request.httprequest.get_data(cache=False)
        token = request.httprequest.headers.get('X-Device-Token') or ''
        device = request.env['srijon.attendance.device'].sudo()._find_by_token(token)
        if not device:
            return self._reply({'error': 'invalid_token'}, 401)
        try:
            payload = json.loads(body or b'{}')
            punches = payload['punches']
            rows = [(str(p['card_id']).strip(), str(p['time']), False) for p in punches]
        except (ValueError, KeyError, TypeError):
            return self._reply({'error': 'invalid_payload'}, 400)
        if len(rows) > MAX_PUNCHES:
            return self._reply({'error': 'too_many_punches', 'limit': MAX_PUNCHES}, 413)
        punch_model = request.env['srijon.attendance.punch'].sudo().with_company(device.company_id)
        return self._reply(punch_model._ingest(rows, device)[1], 200)

    def _reply(self, data, status):
        return request.make_json_response(data, status=status)
