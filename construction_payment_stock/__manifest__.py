{
    'name': 'Construction Check Payment to Store Balance Control',
    'version': '19.0.1.0.0',
    'category': 'Construction/Inventory',
    'summary': 'Tracks Check Payments -> Store Receipts -> Site Issues -> Live Store Balance',
    'depends': ['account', 'stock', 'project'],
    'data': [
        'security/ir.model.access.csv',
        'views/payment_stock_views.xml',
    ],
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
