def _keep_hr_layout(env):
    """The LC layout settings now drive the shared theme: start them from what the HR users already see."""
    params = env['ir.config_parameter'].sudo()
    for key in ('menu_layout', 'chatter_default_hidden'):
        value = env['ir.config_parameter'].sudo().search([('key', '=', f'srijon_hr.{key}')]).value
        if value and not params.search_count([('key', '=', f'lc_flow.{key}')]):
            params.create({'key': f'lc_flow.{key}', 'value': value})
