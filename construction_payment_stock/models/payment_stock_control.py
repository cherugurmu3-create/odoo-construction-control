import re
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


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


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    construction_payment_ids = fields.One2many(
        "account.payment",
        "employee_id",
        string="Construction Checks",
    )
    open_advance_balance = fields.Monetary(
        string="Open Check Advance Balance",
        compute="_compute_open_advance_balance",
        currency_field="currency_id",
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        default=lambda self: self.env.company.currency_id,
    )

    @api.depends(
        "construction_payment_ids.state",
        "construction_payment_ids.employee_advance_balance",
    )
    def _compute_open_advance_balance(self):
        for emp in self:
            active_payments = emp.construction_payment_ids.filtered(
                lambda p: p.is_construction_material
                and p.is_received_by_employee
                and p.state != "cancel"
            )
            emp.open_advance_balance = sum(
                active_payments.mapped("employee_advance_balance")
            )


class AccountPayment(models.Model):
    _inherit = "account.payment"

    is_construction_material = fields.Boolean(
        string="Construction Material Check",
        default=False,
    )
    is_received_by_employee = fields.Boolean(
        string="Received by Employee",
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

    # Employee taking check, buying items & bringing supplier invoice
    employee_id = fields.Many2one(
        "hr.employee",
        string="Employee",
    )
    supplier_invoice_ref = fields.Char(
        string="Supplier Invoice No.",
    )
    supplier_invoice_date = fields.Date(
        string="Supplier Invoice Date",
    )
    invoice_submitted = fields.Boolean(
        string="Supplier Invoice Brought",
        default=False,
    )

    # Optional accounts for auto VAT/WHT on payment & Stock Debit/Employee credit on receipt
    vat_account_id = fields.Many2one(
        "account.account",
        string="VAT Account",
        check_company=True,
    )
    wht_account_id = fields.Many2one(
        "account.account",
        string="Withholding Tax Account",
        check_company=True,
    )
    employee_advance_account_id = fields.Many2one(
        "account.account",
        string="Employee Advance Account",
        check_company=True,
    )
    stock_debit_account_id = fields.Many2one(
        "account.account",
        string="Stock / Inventory Debit Account",
        check_company=True,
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
            ("3_goods", "Goods / Materials (> 20,000)"),
            ("2_goods", "Goods / Materials 2% (> 20,000)"),
            ("3_services", "Services (>= 10,000)"),
            ("30_notins", "No TIN / Non-Registered (30%)"),
        ],
        string="Withholding Type",
        default="3_goods",
    )

    vat_amount = fields.Monetary(
        string="VAT Amount",
        compute="_compute_ethiopian_taxes",
        store=True,
        currency_field="currency_id",
    )
    withholding_amount = fields.Monetary(
        string="Withholding Tax",
        compute="_compute_ethiopian_taxes",
        store=True,
        currency_field="currency_id",
    )
    net_material_advance = fields.Monetary(
        string="Net Material / Stock Advance",
        compute="_compute_store_balances",
        store=True,
        currency_field="currency_id",
    )
    employee_advance_balance = fields.Monetary(
        string="Employee Balance (0 When Received)",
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

    @api.onchange("is_received_by_employee")
    def _onchange_is_received_by_employee(self):
        for payment in self:
            if not payment.is_received_by_employee:
                payment.employee_id = False

    @api.constrains("is_construction_material", "is_received_by_employee", "employee_id")
    def _check_employee_required_when_received_by_employee(self):
        for payment in self:
            if (
                payment.is_construction_material
                and payment.is_received_by_employee
                and not payment.employee_id
            ):
                raise ValidationError(
                    "Employee is mandatory when 'Received by Employee' is selected."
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

            gross = payment.amount or 0.0
            vat_pct = float(payment.vat_rate or 0) / 100.0
            payment.vat_amount = round(gross * vat_pct, 2)

            wht_type = payment.wht_rate or "0"
            if wht_type == "3_goods" and gross > 20000.0:
                payment.withholding_amount = round(gross * 0.03, 2)
            elif wht_type == "2_goods" and gross > 20000.0:
                payment.withholding_amount = round(gross * 0.02, 2)
            elif wht_type == "3_services" and gross >= 10000.0:
                payment.withholding_amount = round(gross * 0.03, 2)
            elif wht_type == "30_notins":
                payment.withholding_amount = round(gross * 0.30, 2)
            else:
                payment.withholding_amount = 0.0

    @api.depends(
        "amount",
        "vat_amount",
        "withholding_amount",
        "is_construction_material",
        "is_received_by_employee",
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
            payment.employee_advance_balance = (
                unspent_advance
                if (
                    payment.is_construction_material
                    and payment.is_received_by_employee
                )
                else 0.0
            )

    def _apply_construction_tax_journal_lines(self):
        for payment in self:
            if not payment.is_construction_material or not payment.move_id:
                continue

            vat = round(payment.vat_amount or 0.0, 2)
            wht = round(payment.withholding_amount or 0.0, 2)
            if not vat and not wht:
                continue

            move = payment.move_id
            partner_lines = move.line_ids.filtered(
                lambda l: l.account_id.account_type
                in ("asset_receivable", "liability_payable")
            )
            if not partner_lines:
                continue

            base_line = partner_lines[0]
            if base_line.debit <= 0:
                continue

            new_advance_debit = round(max(base_line.debit - vat - wht, 0.0), 2)
            if new_advance_debit + vat + wht != round(base_line.debit, 2):
                raise UserError(
                    "Construction tax split does not match the payment debit amount."
                )

            if vat and not payment.vat_account_id:
                raise UserError(
                    "Please select a VAT Account before confirming a check with VAT Amount."
                )
            if wht and not payment.wht_account_id:
                raise UserError(
                    "Please select a Withholding Tax Account before confirming a check with Withholding Tax."
                )

            commands = [(1, base_line.id, {"debit": new_advance_debit, "credit": 0.0})]
            partner_id = payment.partner_id.id or base_line.partner_id.id

            if vat:
                commands.append(
                    (
                        0,
                        0,
                        {
                            "name": f"VAT ({payment.vat_rate}%) - {payment.check_number or payment.name or 'Check'}",
                            "account_id": payment.vat_account_id.id,
                            "partner_id": partner_id,
                            "debit": vat,
                            "credit": 0.0,
                        },
                    )
                )

            if wht:
                commands.append(
                    (
                        0,
                        0,
                        {
                            "name": f"Withholding Tax ({payment.wht_rate}) - {payment.check_number or payment.name or 'Check'}",
                            "account_id": payment.wht_account_id.id,
                            "partner_id": partner_id,
                            "debit": 0.0,
                            "credit": wht,
                        },
                    )
                )

            was_posted = move.state == "posted"
            if was_posted:
                move.button_draft()
            move.with_context(skip_account_move_synchronization=True).write(
                {"line_ids": commands}
            )
            if was_posted:
                move.action_post()

    def action_post(self):
        self._check_employee_required_when_received_by_employee()
        res = super().action_post()
        self._apply_construction_tax_journal_lines()
        return res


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

    def _post_receipt_stock_debit_move(self):
        for picking in self:
            if (
                picking.state != "done"
                or picking.picking_type_code != "incoming"
                or not picking.source_payment_id
            ):
                continue

            payment = picking.source_payment_id
            if not payment.is_construction_material:
                continue

            amount = round(picking.total_picking_value or 0.0, 2)
            if amount <= 0:
                continue

            if payment.stock_debit_account_id and payment.employee_advance_account_id:
                journal = payment.journal_id
                if not journal:
                    continue
                holder_label = (
                    payment.employee_id.name
                    if (payment.is_received_by_employee and payment.employee_id)
                    else (payment.partner_id.name or "Supplier")
                )
                move_vals = {
                    "journal_id": journal.id,
                    "date": fields.Date.context_today(self),
                    "ref": f"{picking.name} - {holder_label}",
                    "line_ids": [
                        (
                            0,
                            0,
                            {
                                "name": f"Stock Receipt Debit ({picking.name})",
                                "account_id": payment.stock_debit_account_id.id,
                                "partner_id": payment.partner_id.id,
                                "debit": amount,
                                "credit": 0.0,
                            },
                        ),
                        (
                            0,
                            0,
                            {
                                "name": f"Advance / Balance Settlement ({holder_label})",
                                "account_id": payment.employee_advance_account_id.id,
                                "partner_id": payment.partner_id.id,
                                "debit": 0.0,
                                "credit": amount,
                            },
                        ),
                    ],
                }
                move = self.env["account.move"].create(move_vals)
                move.action_post()

    def _action_done(self):
        res = super()._action_done()
        self._compute_total_picking_value()
        self.mapped("source_payment_id")._compute_store_balances()
        self._post_receipt_stock_debit_move()
        return res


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
