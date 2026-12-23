{
    'name': 'NexHR and Import & LC on One Database',
    'version': '20.0.1.0.0',
    'category': 'Technical',
    'summary': 'One left menu and one layout setting when HR and Import & LC are installed together',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['lc_flow', 'srijon_ui_theme', 'srijon_hr_settings'],
    'data': ['views/res_config_settings_views.xml'],
    # Both products carry the same theme so that each can be installed alone. Together only the LC copy is loaded.
    'assets': {
        'web._assets_primary_variables': [
            ('remove', 'srijon_ui_theme/static/src/theme/primary_variables.scss'),
        ],
        'web.assets_backend': [
            ('remove', 'srijon_ui_theme/static/src/theme/backend_theme.scss'),
            ('remove', 'srijon_ui_theme/static/src/webclient/**/*'),
            ('remove', 'srijon_ui_theme/static/src/chatter/**/*'),
            ('remove', 'srijon_ui_theme/static/src/form/**/*'),
            ('remove', 'srijon_ui_theme/static/src/list/**/*'),
        ],
    },
    'post_init_hook': '_keep_hr_layout',
    'auto_install': True,
}
