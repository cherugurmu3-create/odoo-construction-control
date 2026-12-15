import re
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.onchange("vat", "country_id")
    def _onchange_ethiopian_tin_format(self):
        for partner in self:
            if partner.vat:
                cleaned = re.sub(r"\s+", "", partner.vat.strip())
                if partner.country_id and partner.country_id.code == "ET":
                    if re.fullmatch(r"\d{10}(?:-\d+)?", cleaned):
                        partner.vat = cleaned

    @api.depends("name", "vat", "country_id")
    def _compute_display_name(self):
        super()._compute_display_name()
        for partner in self:
            if partner.name and partner.vat:
                tin_clean = partner.vat.strip()
                if tin_clean not in (partner.display_name or ""):
                    partner.display_name = f"{partner.display_name} [{tin_clean}]"


class AccountPayment(models.Model):
    _inherit = "account.payment"

    is_construction_material = fields.Boolean(
        string="Construction Material Check",
        default=False,
    )
    check_number = fields.Char(string="Check Number")
    construction_project_id = fields.Many2one(
        "project.project", string="Construction Project"
    )
    partner_tin = fields.Char(
        string="Supplier TIN",
        compute="_compute_partner_tin",
        store=True,
        readonly=False,
    )

    vat_rate = fields.Selection(
        [
            ("0", "No VAT (0%)"),
            ("15", "VAT 15%"),
        ],
        string="VAT Rate",
        default="15",
    )
    wht_rate = fields.Selection(
        [
            ("0", "No Withholding (0%)"),
            ("2", "2% (Goods / Construction Materials)"),
            ("10", "10% (Services / Consultancy)"),
            ("30", "30% (No TIN / Non-Registered)"),
        ],
        string="Withholding Rate",
        default="2",
    )

    vat_amount = fields.Monetary(
        string="VAT Amount",
        compute="_compute_ethiopian_taxes",
        store=True,
        readonly=False,
        currency_field="currency_id",
    )
    withholding_amount = fields.Monetary(
        string="Withholding Tax",
        compute="_compute_ethiopian_taxes",
        store=True,
        readonly=False,
        currency_field="currency_id",
    )
    net_material_advance = fields.Monetary(
        string="Net Material / Stock Advance",
        compute="_compute_store_balances",
        store=True,
        currency_field="currency_id",
    )

    receipt_ids = fields.One2many(
        "stock.picking",
        "source_payment_id",
        string="Store Receipts",
    )

    total_received_value = fields.Monetary(
        string="Total Received Value",
        compute="_compute_store_balances",
        store=True,
        currency_field="currency_id",
    )
    total_issued_value = fields.Monetary(
        string="Total Issued to Site Value",
        compute="_compute_store_balances",
        store=True,
        currency_field="currency_id",
    )
    remaining_store_value = fields.Monetary(
        string="Remaining Store Value",
        compute="_compute_store_balances",
        store=True,
        currency_field="currency_id",
    )
    unspent_check_balance = fields.Monetary(
        string="Unspent Check Balance",
        compute="_compute_store_balances",
        store=True,
        currency_field="currency_id",
    )

    @api.depends("partner_id", "partner_id.vat")
    def _compute_partner_tin(self):
        for payment in self:
            if payment.partner_id and payment.partner_id.vat:
                payment.partner_tin = payment.partner_id.vat.strip()
            else:
                payment.partner_tin = False

    @api.constrains("partner_tin", "is_construction_material")
    def _check_ethiopian_tin(self):
        for payment in self:
            if payment.is_construction_material and payment.partner_tin:
                tin_val = payment.partner_tin.strip()
                if not re.fullmatch(r"(?:ET)?\d{10}(?:-\d+)?", tin_val, re.IGNORECASE):
                    raise ValidationError(
                        "Invalid Ethiopian TIN: must be 10 digits (e.g. 0012814908), "
                        "optional ET prefix, or branch suffix like -14."
                    )

    @api.depends("amount", "vat_rate", "wht_rate", "is_construction_material")
    def _compute_ethiopian_taxes(self):
        for payment in self:
            if not payment.is_construction_material or not payment.amount:
                payment.vat_amount = 0.0
                payment.withholding_amount = 0.0
                continue

            gross = payment.amount
            vat_pct = float(payment.vat_rate or 0) / 100.0
            wht_pct = float(payment.wht_rate or 0) / 100.0

            base_amount = gross / (1.0 + vat_pct) if vat_pct else gross
            payment.vat_amount = round(gross - base_amount, 2)
            payment.withholding_amount = round(base_amount * wht_pct, 2)

    @api.depends(
        "amount",
        "vat_amount",
        "withholding_amount",
        "is_construction_material",
        "receipt_ids.state",
        "receipt_ids.picking_type_code",
        "receipt_ids.total_picking_value",
        "receipt_ids.issued_value",
        "receipt_ids.remaining_balance_value",
    )
    def _compute_store_balances(self):
        for payment in self:
            gross = payment.amount or 0.0
            vat = payment.vat_amount or 0.0
            wht = payment.withholding_amount or 0.0
            net_advance = (
                max(gross - vat - wht, 0.0)
                if payment.is_construction_material
                else gross
            )

            done_receipts = payment.receipt_ids.filtered(
                lambda p: p.state == "done" and p.picking_type_code == "incoming"
            )
            received_val = sum(done_receipts.mapped("total_picking_value"))
            issued_val = sum(done_receipts.mapped("issued_value"))
            remaining_store = max(received_val - issued_val, 0.0)
            unspent_advance = max(net_advance - received_val, 0.0)

            payment.net_material_advance = net_advance
            payment.total_received_value = received_val
            payment.total_issued_value = issued_val
            payment.remaining_store_value = remaining_store
            payment.unspent_check_balance = unspent_advance


class StockPicking(models.Model):
    _inherit = "stock.picking"

    source_payment_id = fields.Many2one(
        "account.payment",
        string="Source Payment",
        domain="[('is_construction_material', '=', True)]",
    )
    source_receipt_id = fields.Many2one(
        "stock.picking",
        string="Source Receipt",
        domain="[('picking_type_code', '=', 'incoming'), ('state', '=', 'done')]",
    )
    child_issue_ids = fields.One2many(
        "stock.picking",
        "source_receipt_id",
        string="Site Issues",
    )
    construction_project_id = fields.Many2one(
        "project.project",
        string="Construction Project",
        compute="_compute_project_from_source",
        store=True,
        readonly=False,
        recursive=True,
    )
    total_picking_value = fields.Monetary(
        string="Total Picking Value",
        compute="_compute_total_picking_value",
        store=True,
        currency_field="currency_id",
    )
    issued_value = fields.Monetary(
        string="Issued Value",
        compute="_compute_issue_balance",
        store=True,
        currency_field="currency_id",
    )
    remaining_balance_value = fields.Monetary(
        string="Remaining Balance Value",
        compute="_compute_issue_balance",
        store=True,
        currency_field="currency_id",
    )
    remaining_receipt_qty = fields.Float(
        string="Remaining Receipt Qty",
        compute="_compute_remaining_receipt_qty",
        store=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        default=lambda self: self.env.company.currency_id,
    )

    @api.depends(
        "source_payment_id",
        "source_payment_id.construction_project_id",
        "source_receipt_id",
        "source_receipt_id.construction_project_id",
    )
    def _compute_project_from_source(self):
        for picking in self:
            if (
                picking.source_payment_id
                and picking.source_payment_id.construction_project_id
            ):
                picking.construction_project_id = (
                    picking.source_payment_id.construction_project_id
                )
            elif (
                picking.source_receipt_id
                and picking.source_receipt_id.construction_project_id
            ):
                picking.construction_project_id = (
                    picking.source_receipt_id.construction_project_id
                )

    @api.depends(
        "move_ids.line_total_value",
        "move_ids.product_uom_qty",
        "move_ids.unit_purchase_price",
    )
    def _compute_total_picking_value(self):
        for picking in self:
            picking.total_picking_value = sum(picking.move_ids.mapped("line_total_value"))

    @api.depends(
        "total_picking_value",
        "child_issue_ids.state",
        "child_issue_ids.total_picking_value",
    )
    def _compute_issue_balance(self):
        for picking in self:
            done_issues = picking.child_issue_ids.filtered(lambda p: p.state == "done")
            issued = sum(done_issues.mapped("total_picking_value"))
            picking.issued_value = issued
            picking.remaining_balance_value = max(
                (picking.total_picking_value or 0.0) - issued, 0.0
            )

    @api.depends(
        "move_ids.product_uom_qty",
        "child_issue_ids.state",
        "child_issue_ids.move_ids.product_uom_qty",
    )
    def _compute_remaining_receipt_qty(self):
        for picking in self:
            receipt_qty = sum(picking.move_ids.mapped("product_uom_qty"))
            done_issues = picking.child_issue_ids.filtered(lambda p: p.state == "done")
            issued_qty = sum(
                sum(issue.move_ids.mapped("product_uom_qty")) for issue in done_issues
            )
            picking.remaining_receipt_qty = max(receipt_qty - issued_qty, 0.0)


class StockMove(models.Model):
    _inherit = "stock.move"

    unit_purchase_price = fields.Monetary(
        string="Unit Purchase Price",
        currency_field="currency_id",
    )
    line_total_value = fields.Monetary(
        string="Line Total Value",
        compute="_compute_line_total_value",
        store=True,
        currency_field="currency_id",
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        default=lambda self: self.env.company.currency_id,
    )

    @api.depends("product_uom_qty", "unit_purchase_price")
    def _compute_line_total_value(self):
        for move in self:
            qty = move.product_uom_qty or 0.0
            price = move.unit_purchase_price or 0.0
            move.line_total_value = round(qty * price, 2)
