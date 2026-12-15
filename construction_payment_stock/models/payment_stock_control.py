from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    is_construction_material = fields.Boolean(
        string='Construction Material Check',
        default=False,
    )
    check_number = fields.Char(string='Check Number', tracking=True)
    construction_project_id = fields.Many2one(
        'project.project',
        string='Target Construction Project',
    )
    partner_tin = fields.Char(
        related='partner_id.vat',
        string='Supplier / Payee TIN',
        readonly=False,
        store=True,
    )
    vat_amount = fields.Monetary(
        string='VAT Amount (e.g. 15%)',
        currency_field='currency_id',
    )
    withholding_amount = fields.Monetary(
        string='Withholding Tax',
        currency_field='currency_id',
    )
    net_material_advance = fields.Monetary(
        string='Net Material / Stock Advance',
        compute='_compute_net_material_advance',
        store=True,
        currency_field='currency_id',
        help='Check amount less VAT and withholding tax (basis for material/stock value).',
    )
    receipt_ids = fields.One2many(
        'stock.picking',
        'source_payment_id',
        string='Store Receipts',
    )

    total_received_value = fields.Monetary(
        string='Total Received Value',
        compute='_compute_reconciliation_balances',
        store=True,
        currency_field='currency_id',
    )
    total_issued_value = fields.Monetary(
        string='Total Issued to Site Value',
        compute='_compute_reconciliation_balances',
        store=True,
        currency_field='currency_id',
    )
    remaining_store_value = fields.Monetary(
        string='Remaining Store Balance Value',
        compute='_compute_reconciliation_balances',
        store=True,
        currency_field='currency_id',
    )
    unspent_check_balance = fields.Monetary(
        string='Unspent Material Advance',
        compute='_compute_reconciliation_balances',
        store=True,
        currency_field='currency_id',
    )

    @api.depends('amount', 'vat_amount', 'withholding_amount')
    def _compute_net_material_advance(self):
        for payment in self:
            vat = payment.vat_amount or 0.0
            wht = payment.withholding_amount or 0.0
            payment.net_material_advance = payment.amount - vat - wht

    @api.depends(
        'amount',
        'net_material_advance',
        'receipt_ids.state',
        'receipt_ids.total_picking_value',
        'receipt_ids.issued_value',
    )
    def _compute_reconciliation_balances(self):
        for payment in self:
            done_receipts = payment.receipt_ids.filtered(lambda r: r.state == 'done')
            received = sum(done_receipts.mapped('total_picking_value'))
            issued = sum(done_receipts.mapped('issued_value'))
            advance_base = payment.net_material_advance if payment.is_construction_material else payment.amount
            payment.total_received_value = received
            payment.total_issued_value = issued
            payment.remaining_store_value = received - issued
            payment.unspent_check_balance = advance_base - received


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    source_payment_id = fields.Many2one(
        'account.payment',
        string='Source Check Payment',
        domain="[('is_construction_material', '=', True), ('state', '=', 'posted')]",
        help='Check payment funding this store receipt.',
    )
    source_receipt_id = fields.Many2one(
        'stock.picking',
        string='Source Store Receipt',
        domain="[('picking_type_code', '=', 'incoming'), ('state', '=', 'done')]",
        help='Store receipt batch from which materials are being issued.',
    )
    construction_project_id = fields.Many2one(
        'project.project',
        string='Construction Project / Site',
    )
    issue_picking_ids = fields.One2many(
        'stock.picking',
        'source_receipt_id',
        string='Site Issues',
    )

    total_picking_value = fields.Monetary(
        string='Total Picking Value',
        compute='_compute_picking_values',
        store=True,
    )
    issued_value = fields.Monetary(
        string='Issued Value',
        compute='_compute_picking_values',
        store=True,
    )
    remaining_balance_value = fields.Monetary(
        string='Remaining Store Balance Value',
        compute='_compute_picking_values',
        store=True,
    )
    currency_id = fields.Many2one(
        'res.currency',
        default=lambda self: self.env.company.currency_id,
    )

    @api.depends(
        'move_ids.quantity',
        'move_ids.unit_purchase_price',
        'state',
        'issue_picking_ids.state',
        'issue_picking_ids.total_picking_value',
    )
    def _compute_picking_values(self):
        for picking in self:
            val = sum(
                m.quantity * m.unit_purchase_price for m in picking.move_ids
            )
            picking.total_picking_value = val
            if picking.picking_type_code == 'incoming':
                done_issues = picking.issue_picking_ids.filtered(lambda i: i.state == 'done')
                issued = sum(done_issues.mapped('total_picking_value'))
                picking.issued_value = issued
                picking.remaining_balance_value = (val if picking.state == 'done' else 0.0) - issued
            else:
                picking.issued_value = 0.0
                picking.remaining_balance_value = 0.0

    def button_validate(self):
        for picking in self:
            if picking.picking_type_code == 'incoming' and picking.source_payment_id:
                payment = picking.source_payment_id
                cap_amount = payment.net_material_advance if payment.net_material_advance > 0 else payment.amount
                already_received = sum(
                    payment.receipt_ids.filtered(
                        lambda r: r.state == 'done' and r.id != picking.id
                    ).mapped('total_picking_value')
                )
                if already_received + picking.total_picking_value > cap_amount + 0.01:
                    raise ValidationError(_(
                        "Receipt value (%.2f) plus prior receipts (%.2f) exceeds Check Payment #%s net material advance (%.2f)."
                    ) % (
                        picking.total_picking_value,
                        already_received,
                        payment.check_number or payment.name,
                        cap_amount,
                    ))

            if picking.picking_type_code in ('outgoing', 'internal') and picking.source_receipt_id:
                receipt = picking.source_receipt_id
                for move in picking.move_ids:
                    received_qty = sum(
                        receipt.move_ids.filtered(
                            lambda m: m.product_id == move.product_id
                        ).mapped('quantity')
                    )
                    prior_issued_qty = sum(
                        receipt.issue_picking_ids.filtered(
                            lambda i: i.state == 'done' and i.id != picking.id
                        ).mapped('move_ids').filtered(
                            lambda m: m.product_id == move.product_id
                        ).mapped('quantity')
                    )
                    available_qty = received_qty - prior_issued_qty
                    if move.quantity > available_qty + 0.0001:
                        raise ValidationError(_(
                            "Cannot issue %.2f of '%s'. Only %.2f remaining in store from Receipt %s."
                        ) % (
                            move.quantity,
                            move.product_id.display_name,
                            available_qty,
                            receipt.name,
                        ))
        return super().button_validate()


class StockMove(models.Model):
    _inherit = 'stock.move'

    unit_purchase_price = fields.Float(
        string='Unit Cost (Check Rate)',
        digits='Product Price',
    )
    line_total_value = fields.Float(
        string='Line Value',
        compute='_compute_line_total_value',
        store=True,
    )
    remaining_receipt_qty = fields.Float(
        string='Remaining Store Qty',
        compute='_compute_remaining_receipt_qty',
    )

    @api.depends('quantity', 'unit_purchase_price')
    def _compute_line_total_value(self):
        for move in self:
            move.line_total_value = move.quantity * move.unit_purchase_price

    @api.onchange('product_id', 'picking_id.source_receipt_id')
    def _onchange_product_copy_receipt_price(self):
        for move in self:
            receipt = move.picking_id.source_receipt_id
            if receipt and move.product_id:
                src_line = receipt.move_ids.filtered(
                    lambda m: m.product_id == move.product_id
                )[:1]
                if src_line:
                    move.unit_purchase_price = src_line.unit_purchase_price

    def _compute_remaining_receipt_qty(self):
        for move in self:
            picking = move.picking_id
            if picking.picking_type_code == 'incoming' and picking.state == 'done':
                issued = sum(
                    picking.issue_picking_ids.filtered(
                        lambda i: i.state == 'done'
                    ).mapped('move_ids').filtered(
                        lambda m: m.product_id == move.product_id
                    ).mapped('quantity')
                )
                move.remaining_receipt_qty = move.quantity - issued
            else:
                move.remaining_receipt_qty = 0.0
