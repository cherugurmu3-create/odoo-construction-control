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

    vat_account_id = fields.Many2one(
        "account.account",
        string="VAT Account (Input VAT)",
        compute="_compute_default_accounts",
        store=True,
        readonly=False,
    )
    wht_account_id = fields.Many2one(
        "account.account",
        string="Withholding Tax Account (WHT Payable)",
        compute="_compute_default_accounts",
        store=True,
        readonly=False,
    )
    employee_advance_account_id = fields.Many2one(
        "account.account",
        string="Advance / Receivable Account",
        compute="_compute_default_accounts",
        store=True,
        readonly=False,
    )
    stock_debit_account_id = fields.Many2one(
        "account.account",
        string="Stock / Inventory Debit Account",
        compute="_compute_default_accounts",
        store=True,
        readonly=False,
    )

    tax_move_id = fields.Many2one(
        "account.move",
        string="Tax & Advance Entry",
        readonly=True,
        copy=False,
    )
    tax_move_line_ids = fields.One2many(
        related="tax_move_id.line_ids",
        string="Tax & Advance Split Lines",
        readonly=True,
    )
    payment_move_line_ids = fields.One2many(
        related="move_id.line_ids",
        string="Base Payment Journal Lines",
        readonly=True,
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

    def _find_default_account(
        self, codes=None, keywords=None, account_types=None, fallback=None
    ):
        Account = self.env["account.account"]
        company = self.company_id or self.env.company
        base_domain = []
        if "company_ids" in Account._fields:
            base_domain.append(("company_ids", "in", [company.id]))
        elif "company_id" in Account._fields:
            base_domain.append(("company_id", "=", company.id))

        if codes and "code" in Account._fields:
            for code in codes:
                acc = Account.search(
                    list(base_domain) + [("code", "=ilike", code)], limit=1
                )
                if acc:
                    return acc

        for kw in keywords or []:
            domain = list(base_domain) + [("name", "ilike", kw)]
            if account_types and "account_type" in Account._fields:
                domain.append(("account_type", "in", account_types))
            acc = Account.search(domain, limit=1)
            if acc:
                return acc

        if account_types and "account_type" in Account._fields:
            acc = Account.search(
                list(base_domain) + [("account_type", "in", account_types)], limit=1
            )
            if acc:
                return acc

        return fallback or Account.search(base_domain, limit=1)

    @api.depends("company_id", "journal_id", "partner_id", "is_construction_material")
    def _compute_default_accounts(self):
        for payment in self:
            fallback_acc = (
                payment.partner_id.property_account_payable_id
                or (
                    payment.journal_id.outbound_payment_method_line_ids[:1].payment_account_id
                    if payment.journal_id
                    else False
                )
            )
            if not payment.vat_account_id:
                payment.vat_account_id = payment._find_default_account(
                    codes=["1350", "1107.001", "2402", "2260"],
                    keywords=["input vat", "vat receivable", "vat"],
                    account_types=["asset_current", "liability_current"],
                    fallback=fallback_acc,
                )
            if not payment.wht_account_id:
                payment.wht_account_id = payment._find_default_account(
                    codes=["2270", "2403"],
                    keywords=["withholding tax payable", "withholding", "wht"],
                    account_types=["liability_current", "asset_current"],
                    fallback=fallback_acc,
                )
            if not payment.employee_advance_account_id:
                payment.employee_advance_account_id = payment._find_default_account(
                    codes=["1104", "1310", "1040"],
                    keywords=["employee advance", "advance", "receivable"],
                    account_types=["asset_current", "asset_receivable"],
                    fallback=fallback_acc,
                )
            if not payment.stock_debit_account_id:
                payment.stock_debit_account_id = payment._find_default_account(
                    codes=["1411", "1030", "1105"],
                    keywords=["construction material", "material", "inventory", "stock"],
                    account_types=["asset_current", "expense"],
                    fallback=fallback_acc,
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
        AccountMove = self.env["account.move"]
        for payment in self:
            if not payment.is_construction_material or payment.tax_move_id:
                continue

            payment._compute_default_accounts()

            vat = round(payment.vat_amount or 0.0, 2)
            wht = round(payment.withholding_amount or 0.0, 2)
            if not vat and not wht:
                continue

            vat_acc = payment.vat_account_id
            wht_acc = payment.wht_account_id
            adv_acc = payment.employee_advance_account_id
            if not adv_acc:
                continue

            partner_id = payment.partner_id.id
            ref_label = payment.check_number or payment.name or "Check"
            line_commands = []

            if vat and vat_acc:
                line_commands.append(
                    (
                        0,
                        0,
                        {
                            "name": f"Input VAT ({payment.vat_rate}%) - {ref_label}",
                            "account_id": vat_acc.id,
                            "partner_id": partner_id,
                            "debit": vat,
                            "credit": 0.0,
                        },
                    )
                )

            if wht and wht_acc:
                line_commands.append(
                    (
                        0,
                        0,
                        {
                            "name": f"WHT Payable ({payment.wht_rate}) - {ref_label}",
                            "account_id": wht_acc.id,
                            "partner_id": partner_id,
                            "debit": 0.0,
                            "credit": wht,
                        },
                    )
                )

            diff = round(vat - wht, 2)
            if diff > 0:
                line_commands.append(
                    (
                        0,
                        0,
                        {
                            "name": f"Advance / Receivable Tax Offset - {ref_label}",
                            "account_id": adv_acc.id,
                            "partner_id": partner_id,
                            "debit": 0.0,
                            "credit": diff,
                        },
                    )
                )
            elif diff < 0:
                line_commands.append(
                    (
                        0,
                        0,
                        {
                            "name": f"Advance / Receivable WHT Offset - {ref_label}",
                            "account_id": adv_acc.id,
                            "partner_id": partner_id,
                            "debit": abs(diff),
                            "credit": 0.0,
                        },
                    )
                )

            if len(line_commands) >= 2:
                tax_move = AccountMove.create(
                    {
                        "journal_id": payment.journal_id.id,
                        "date": payment.date or fields.Date.context_today(self),
                        "ref": f"Tax Split - {ref_label}",
                        "line_ids": line_commands,
                    }
                )
                tax_move.action_post()
                payment.tax_move_id = tax_move.id

    def action_mark_as_paid(self):
        for payment in self:
            if not payment.move_id or payment.move_id.state != "posted":
                raise UserError("Confirm the payment before marking it as Paid.")

            liquidity_lines = payment.move_id.line_ids.filtered(
                lambda l: not l.reconciled
                and (
                    l.account_id.account_type in ("asset_cash",)
                    or l.account_id
                    in payment.journal_id.outbound_payment_method_line_ids.mapped(
                        "payment_account_id"
                    )
                )
                and (l.debit > 0 or l.credit > 0)
            )
            if not liquidity_lines:
                liquidity_lines = payment.move_id.line_ids.filtered(
                    lambda l: not l.reconciled and (l.debit > 0 or l.credit > 0)
                )

            for line in liquidity_lines:
                amt = round(abs((line.debit or 0.0) - (line.credit or 0.0)), 2)
                if amt <= 0:
                    continue
                counter_account = (
                    payment.employee_advance_account_id
                    or payment.stock_debit_account_id
                    or payment._find_default_account(
                        account_types=["asset_current", "liability_current"]
                    )
                )
                if not counter_account:
                    continue

                is_line_debit = (line.debit or 0.0) > 0
                settlement_move = self.env["account.move"].create(
                    {
                        "journal_id": payment.journal_id.id,
                        "date": fields.Date.context_today(self),
                        "ref": f"Paid Settlement - {payment.check_number or payment.name or ''}",
                        "line_ids": [
                            (
                                0,
                                0,
                                {
                                    "name": f"Check Paid Settlement ({payment.check_number or payment.name})",
                                    "account_id": line.account_id.id,
                                    "partner_id": payment.partner_id.id,
                                    "debit": 0.0 if is_line_debit else amt,
                                    "credit": amt if is_line_debit else 0.0,
                                },
                            ),
                            (
                                0,
                                0,
                                {
                                    "name": f"Clearing Offset ({payment.check_number or payment.name})",
                                    "account_id": counter_account.id,
                                    "partner_id": payment.partner_id.id,
                                    "debit": amt if is_line_debit else 0.0,
                                    "credit": 0.0 if is_line_debit else amt,
                                },
                            ),
                        ],
                    }
                )
                settlement_move.action_post()
                matching_line = settlement_move.line_ids.filtered(
                    lambda l: l.account_id.id == line.account_id.id and not l.reconciled
                )
                if matching_line:
                    (line + matching_line[0]).reconcile()

    def action_post(self):
        self._check_employee_required_when_received_by_employee()
        res = super().action_post()
        self._apply_construction_tax_journal_lines()
        return res


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _default_user_project(self):
        user = self.env.user
        if "construction_project_id" in user._fields and user.construction_project_id:
            return user.construction_project_id.id
        emp = self.env["hr.employee"].search([("user_id", "=", user.id)], limit=1)
        if emp and "construction_project_id" in emp._fields and emp.construction_project_id:
            return emp.construction_project_id.id
        return self.env["project.project"].search([], limit=1).id

    receipt_source_type = fields.Selection(
        [
            ("payment", "Linked from Construction Payment"),
            ("project_transfer", "Transfer from Other Project"),
        ],
        string="Receipt Source Type",
        default="payment",
    )
    source_payment_id = fields.Many2one(
        "account.payment",
        string="Source Payment",
        domain="[('is_construction_material', '=', True)]",
    )
    source_transfer_picking_id = fields.Many2one(
        "stock.picking",
        string="Transfer Source Picking",
        domain="[('state', '=', 'done'), ('id', '!=', id)]",
    )
    source_project_id = fields.Many2one(
        "project.project",
        string="Transferred From Project",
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
        string="Receiving Project / Store",
        compute="_compute_from_source",
        store=True,
        readonly=False,
        recursive=True,
    )

    # Practical construction store receipt fields
    delivery_note_ref = fields.Char(string="Waybill / Delivery Note No.")
    delivery_date = fields.Date(
        string="Delivery Date",
        default=fields.Date.context_today,
    )
    store_location_id = fields.Many2one(
        "stock.location",
        string="Store / Yard Location",
        domain="[('usage', '=', 'internal')]",
    )
    inspection_passed = fields.Boolean(
        string="Quality / Quantity Inspected",
        default=True,
    )
    receipt_remark = fields.Text(string="Receipt Remark")

    payment_check_number = fields.Char(
        related="source_payment_id.check_number",
        string="Check Number",
        readonly=True,
    )
    payment_partner_tin = fields.Char(
        related="source_payment_id.partner_tin",
        string="Supplier TIN",
        readonly=True,
    )
    payment_net_advance = fields.Monetary(
        related="source_payment_id.net_material_advance",
        string="Payment Net Material Advance",
        currency_field="currency_id",
        readonly=True,
    )
    payment_unspent_balance = fields.Monetary(
        related="source_payment_id.unspent_check_balance",
        string="Payment Unspent Balance",
        currency_field="currency_id",
        readonly=True,
    )
    total_picking_value = fields.Monetary(
        string="Material / Receipt Amount",
        compute="_compute_total_picking_value",
        store=True,
        readonly=False,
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
    receipt_move_id = fields.Many2one(
        "account.move",
        string="Receipt Stock Journal Entry",
        readonly=True,
        copy=False,
    )
    receipt_move_line_ids = fields.One2many(
        related="receipt_move_id.line_ids",
        string="Receipt Journal Lines",
        readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        default=lambda self: self.env.company.currency_id,
    )

    @api.onchange("receipt_source_type")
    def _onchange_receipt_source_type(self):
        for picking in self:
            if picking.receipt_source_type == "payment":
                picking.source_transfer_picking_id = False
                picking.source_project_id = False
                if picking.source_payment_id and picking.source_payment_id.construction_project_id:
                    picking.construction_project_id = picking.source_payment_id.construction_project_id
            elif picking.receipt_source_type == "project_transfer":
                picking.source_payment_id = False
                if not picking.construction_project_id:
                    picking.construction_project_id = picking._default_user_project()

    @api.onchange("source_payment_id")
    def _onchange_source_payment_id(self):
        for picking in self:
            payment = picking.source_payment_id
            if payment:
                picking.receipt_source_type = "payment"
                if payment.partner_id:
                    picking.partner_id = payment.partner_id
                if payment.construction_project_id:
                    picking.construction_project_id = payment.construction_project_id
                if not picking.total_picking_value and payment.unspent_check_balance:
                    picking.total_picking_value = payment.unspent_check_balance

    @api.onchange("source_transfer_picking_id")
    def _onchange_source_transfer_picking_id(self):
        for picking in self:
            src = picking.source_transfer_picking_id
            if src:
                picking.receipt_source_type = "project_transfer"
                if src.construction_project_id:
                    picking.source_project_id = src.construction_project_id
                if not picking.construction_project_id:
                    picking.construction_project_id = picking._default_user_project()
                if src.partner_id and not picking.partner_id:
                    picking.partner_id = src.partner_id
                if src.total_picking_value and not picking.total_picking_value:
                    picking.total_picking_value = src.total_picking_value

    @api.depends(
        "receipt_source_type",
        "source_payment_id",
        "source_payment_id.construction_project_id",
        "source_payment_id.partner_id",
        "source_transfer_picking_id",
        "source_transfer_picking_id.construction_project_id",
        "source_receipt_id",
        "source_receipt_id.construction_project_id",
    )
    def _compute_from_source(self):
        for picking in self:
            if (
                picking.receipt_source_type == "payment"
                and picking.source_payment_id
            ):
                if picking.source_payment_id.construction_project_id:
                    picking.construction_project_id = (
                        picking.source_payment_id.construction_project_id
                    )
                if picking.source_payment_id.partner_id and not picking.partner_id:
                    picking.partner_id = picking.source_payment_id.partner_id
            elif (
                picking.receipt_source_type == "project_transfer"
            ):
                if (
                    picking.source_transfer_picking_id
                    and picking.source_transfer_picking_id.construction_project_id
                ):
                    picking.source_project_id = (
                        picking.source_transfer_picking_id.construction_project_id
                    )
                if not picking.construction_project_id:
                    picking.construction_project_id = picking._default_user_project()
            elif (
                picking.source_receipt_id
                and picking.source_receipt_id.construction_project_id
                and not picking.construction_project_id
            ):
                picking.construction_project_id = (
                    picking.source_receipt_id.construction_project_id
                )

    @api.depends(
        "move_ids.line_total_value",
        "move_ids.product_uom_qty",
        "move_ids.quantity",
        "move_ids.unit_purchase_price",
    )
    def _compute_total_picking_value(self):
        for picking in self:
            moves_val = sum(picking.move_ids.mapped("line_total_value"))
            if moves_val:
                picking.total_picking_value = moves_val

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
                or picking.receipt_source_type != "payment"
                or not picking.source_payment_id
                or picking.receipt_move_id
            ):
                continue

            payment = picking.source_payment_id
            if not payment.is_construction_material:
                continue

            amount = round(picking.total_picking_value or 0.0, 2)
            if amount <= 0:
                continue

            payment._compute_default_accounts()
            stock_acc = payment.stock_debit_account_id
            adv_acc = payment.employee_advance_account_id
            journal = payment.journal_id
            if stock_acc and adv_acc and journal:
                holder_label = (
                    payment.employee_id.name
                    if (payment.is_received_by_employee and payment.employee_id)
                    else (payment.partner_id.name or "Supplier")
                )
                move_vals = {
                    "journal_id": journal.id,
                    "date": picking.delivery_date or fields.Date.context_today(self),
                    "ref": f"{picking.name} - {holder_label}",
                    "line_ids": [
                        (
                            0,
                            0,
                            {
                                "name": f"Stock Receipt Debit ({picking.name})",
                                "account_id": stock_acc.id,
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
                                "account_id": adv_acc.id,
                                "partner_id": payment.partner_id.id,
                                "debit": 0.0,
                                "credit": amount,
                            },
                        ),
                    ],
                }
                move = self.env["account.move"].create(move_vals)
                move.action_post()
                picking.receipt_move_id = move.id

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
    line_remark = fields.Char(string="Remark")
    expiry_date = fields.Date(string="Expire Date")
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        default=lambda self: self.env.company.currency_id,
    )

    def _effective_qty(self):
        self.ensure_one()
        if self.quantity:
            return self.quantity
        return self.product_uom_qty or 0.0

    @api.onchange("product_uom_qty", "quantity", "unit_purchase_price")
    def _onchange_line_total_value(self):
        for move in self:
            move._compute_line_total_value()

    @api.depends("product_uom_qty", "quantity", "unit_purchase_price")
    def _compute_line_total_value(self):
        for move in self:
            qty = move._effective_qty()
            price = move.unit_purchase_price or 0.0
            move.line_total_value = round(qty * price, 2)
