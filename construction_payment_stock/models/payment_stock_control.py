import re
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class ResPartner(models.Model):
    _inherit = "res.partner"

    has_business_license = fields.Boolean(
        string="Has Valid Business License",
        default=True,
    )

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
    has_business_license = fields.Boolean(
        string="Valid Business License",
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

    # Ethiopian Construction CoA defaults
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

    wht_move_id = fields.Many2one(
        "account.move",
        string="Withholding Tax Journal Entry",
        readonly=True,
        copy=False,
    )
    wht_move_line_ids = fields.One2many(
        related="wht_move_id.line_ids",
        string="Withholding Tax Journal Lines",
        readonly=True,
    )
    payment_move_line_ids = fields.One2many(
        related="move_id.line_ids",
        string="Payment Journal Lines",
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
            ("3_goods", "Supply of Goods - 3% (>= ETB 20,000)"),
            ("3_services", "Supply of Services - 3% (>= ETB 10,000)"),
            ("30_missing_tin", "Missing TIN / License - 30%"),
        ],
        string="Withholding Tax Rule",
        default="3_goods",
    )
    withholding_amount = fields.Monetary(
        string="Withholding Tax Amount",
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    deduct_wht_from_payment = fields.Boolean(
        string="Deduct WHT From Check Given",
        default=False,
    )

    disbursed_check_amount = fields.Monetary(
        string="Amount Given to Supplier / Employee",
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    net_material_advance = fields.Monetary(
        string="Material / Check Budget",
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    employee_advance_balance = fields.Monetary(
        string="Employee Balance (0 When Received)",
        compute="_compute_withholding_and_balances",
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
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    total_issued_value = fields.Monetary(
        string="Total Issued / Transferred Value",
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    remaining_store_value = fields.Monetary(
        string="Remaining Store Value",
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    unspent_check_balance = fields.Monetary(
        string="Unspent Check Balance",
        compute="_compute_withholding_and_balances",
        store=True,
        currency_field="currency_id",
    )
    has_remaining_payment_balance = fields.Boolean(
        string="Has Remaining Payment Balance",
        compute="_compute_withholding_and_balances",
        store=True,
    )
    is_locked_by_receipt = fields.Boolean(
        string="Locked by Linked Receipt",
        compute="_compute_lock_status",
    )

    @api.depends("receipt_ids", "receipt_ids.state")
    def _compute_lock_status(self):
        for payment in self:
            active_links = payment.receipt_ids.filtered(lambda p: p.state != "cancel")
            payment.is_locked_by_receipt = bool(active_links)

    def write(self, vals):
        protected_fields = {
            "amount",
            "wht_rate",
            "deduct_wht_from_payment",
            "partner_id",
            "construction_project_id",
            "is_construction_material",
        }
        if protected_fields.intersection(vals.keys()) and not self.env.context.get(
            "allow_linked_record_edit"
        ):
            for payment in self:
                active_links = payment.receipt_ids.filtered(
                    lambda p: p.state != "cancel"
                )
                if active_links:
                    names = ", ".join(active_links.mapped("name"))
                    raise UserError(
                        f"Payment {payment.name} is linked to active receipt(s) ({names}) "
                        f"and cannot be edited. Return the receipt(s) to edit or delete them first."
                    )
        return super().write(vals)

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

    @api.depends("partner_id", "partner_id.vat", "partner_id.has_business_license")
    def _compute_partner_tin(self):
        for payment in self:
            if payment.partner_id:
                payment.partner_tin = (
                    payment.partner_id.vat.strip() if payment.partner_id.vat else False
                )
                payment.has_business_license = bool(
                    payment.partner_id.has_business_license
                )
            else:
                payment.partner_tin = False
                payment.has_business_license = True

    @api.constrains("partner_tin", "is_construction_material")
    def _check_ethiopian_tin(self):
        for payment in self:
            if payment.is_construction_material and payment.partner_tin:
                tin_val = payment.partner_tin.strip()
                if tin_val and tin_val != "0000" and not re.fullmatch(
                    r"(?:ET)?\d{10}(?:-\d+)?", tin_val, re.IGNORECASE
                ):
                    raise ValidationError(
                        "Invalid Ethiopian TIN: must be 10 digits (e.g. 0012814908), "
                        "optional ET prefix, or branch suffix like -14."
                    )

    def _compute_wht_amount(self, gross, rule, tin, has_license):
        gross = gross or 0.0
        if not gross or not rule or rule == "0":
            return 0.0
        clean_tin = (tin or "").strip()
        missing_tin_or_license = (
            not clean_tin or clean_tin == "0000" or not has_license
        )
        if rule == "30_missing_tin":
            return round(gross * 0.30, 2)
        if rule == "3_goods" and gross >= 20000.0:
            return round((gross * 0.30 if missing_tin_or_license else gross * 0.03), 2)
        if rule == "3_services" and gross >= 10000.0:
            return round((gross * 0.30 if missing_tin_or_license else gross * 0.03), 2)
        return 0.0

    @api.depends(
        "amount",
        "wht_rate",
        "deduct_wht_from_payment",
        "partner_tin",
        "has_business_license",
        "is_construction_material",
        "is_received_by_employee",
        "receipt_ids.state",
        "receipt_ids.picking_type_code",
        "receipt_ids.grand_total_value",
        "receipt_ids.issued_value",
        "receipt_ids.transferred_out_value",
        "receipt_ids.remaining_balance_value",
    )
    def _compute_withholding_and_balances(self):
        for payment in self:
            gross = round(payment.amount or 0.0, 2)
            wht = (
                payment._compute_wht_amount(
                    gross,
                    payment.wht_rate,
                    payment.partner_tin,
                    payment.has_business_license,
                )
                if payment.is_construction_material
                else 0.0
            )
            given_amount = (
                max(round(gross - wht, 2), 0.0)
                if (payment.is_construction_material and payment.deduct_wht_from_payment)
                else gross
            )

            done_receipts = payment.receipt_ids.filtered(
                lambda p: p.state == "done" and p.picking_type_code == "incoming"
            )
            received_val = round(sum(done_receipts.mapped("grand_total_value")), 2)
            issued_val = round(sum(done_receipts.mapped("issued_value")), 2)
            transferred_out_val = round(
                sum(done_receipts.mapped("transferred_out_value")), 2
            )
            total_out = round(issued_val + transferred_out_val, 2)
            remaining_store = max(round(received_val - total_out, 2), 0.0)
            unspent_advance = max(round(gross - received_val, 2), 0.0)

            payment.withholding_amount = wht
            payment.disbursed_check_amount = given_amount
            payment.net_material_advance = gross
            payment.total_received_value = received_val
            payment.total_issued_value = total_out
            payment.remaining_store_value = remaining_store
            payment.unspent_check_balance = unspent_advance
            payment.has_remaining_payment_balance = unspent_advance > 0.01
            payment.employee_advance_balance = (
                unspent_advance
                if (
                    payment.is_construction_material
                    and payment.is_received_by_employee
                )
                else 0.0
            )

    def _post_withholding_journal_entry(self):
        AccountMove = self.env["account.move"]
        for payment in self:
            if not payment.is_construction_material or payment.wht_move_id:
                continue

            payment._compute_default_accounts()
            payment._compute_withholding_and_balances()
            wht = round(payment.withholding_amount or 0.0, 2)
            if wht <= 0:
                continue

            wht_acc = payment.wht_account_id
            debit_acc = payment.employee_advance_account_id or payment.stock_debit_account_id
            if not wht_acc or not debit_acc or not payment.journal_id:
                continue

            ref_label = payment.check_number or payment.name or "Payment"
            wht_move = AccountMove.create(
                {
                    "journal_id": payment.journal_id.id,
                    "date": payment.date or fields.Date.context_today(self),
                    "ref": f"WHT - {ref_label}",
                    "line_ids": [
                        (
                            0,
                            0,
                            {
                                "name": f"Withholding Tax Clearing ({payment.wht_rate}) - {ref_label}",
                                "account_id": debit_acc.id,
                                "partner_id": payment.partner_id.id,
                                "debit": wht,
                                "credit": 0.0,
                            },
                        ),
                        (
                            0,
                            0,
                            {
                                "name": f"Withholding Tax Payable ({payment.wht_rate}) - {ref_label}",
                                "account_id": wht_acc.id,
                                "partner_id": payment.partner_id.id,
                                "debit": 0.0,
                                "credit": wht,
                            },
                        ),
                    ],
                }
            )
            wht_move.action_post()
            payment.wht_move_id = wht_move.id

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
        self._post_withholding_journal_entry()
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
        domain="[('is_construction_material', '=', True), ('has_remaining_payment_balance', '=', True)]",
    )
    source_transfer_picking_id = fields.Many2one(
        "stock.picking",
        string="Transferred From Receipt / Picking",
        domain="[('state', '=', 'done'), ('id', '!=', id)]",
    )
    source_project_id = fields.Many2one(
        "project.project",
        string="Sender Project (Credited)",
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
    child_transfer_ids = fields.One2many(
        "stock.picking",
        "source_transfer_picking_id",
        string="Project Transfers Out",
    )
    construction_project_id = fields.Many2one(
        "project.project",
        string="Receiver Project / Store (Debited)",
        compute="_compute_from_source",
        store=True,
        readonly=False,
        recursive=True,
    )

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
    payment_disbursed_amount = fields.Monetary(
        related="source_payment_id.disbursed_check_amount",
        string="Check Amount Given",
        currency_field="currency_id",
        readonly=True,
    )
    payment_unspent_balance = fields.Monetary(
        related="source_payment_id.unspent_check_balance",
        string="Payment Unspent Balance",
        currency_field="currency_id",
        readonly=True,
    )

    receipt_vat_rate = fields.Selection(
        [
            ("0", "No VAT (0%)"),
            ("15", "VAT 15%"),
        ],
        string="VAT Rate",
        default="15",
    )
    subtotal_before_vat = fields.Monetary(
        string="Subtotal (Before VAT)",
        compute="_compute_receipt_totals",
        store=True,
        readonly=False,
        currency_field="currency_id",
    )
    receipt_vat_amount = fields.Monetary(
        string="VAT Amount",
        compute="_compute_receipt_totals",
        store=True,
        readonly=False,
        currency_field="currency_id",
    )
    grand_total_value = fields.Monetary(
        string="Grand Total (With VAT)",
        compute="_compute_receipt_totals",
        store=True,
        readonly=False,
        currency_field="currency_id",
    )
    total_picking_value = fields.Monetary(
        string="Material / Receipt Amount",
        related="grand_total_value",
        store=True,
        readonly=False,
        currency_field="currency_id",
    )
    total_transferred_qty = fields.Float(
        string="Total Item QTY",
        compute="_compute_total_transferred_qty",
        store=True,
    )
    transferred_out_value = fields.Monetary(
        string="Transferred Out Value",
        compute="_compute_issue_balance",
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
    receipt_move_id = fields.Many2one(
        "account.move",
        string="Receipt / Transfer Journal Entry",
        readonly=True,
        copy=False,
    )
    receipt_move_line_ids = fields.One2many(
        related="receipt_move_id.line_ids",
        string="Receipt / Transfer Journal Lines",
        readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        default=lambda self: self.env.company.currency_id,
    )
    is_source_transfer_locked = fields.Boolean(
        string="Locked as Source Transfer",
        compute="_compute_source_transfer_lock_status",
    )

    @api.depends("child_transfer_ids", "child_transfer_ids.state", "child_issue_ids", "child_issue_ids.state")
    def _compute_source_transfer_lock_status(self):
        for picking in self:
            active_children = (picking.child_transfer_ids | picking.child_issue_ids).filtered(
                lambda p: p.state != "cancel"
            )
            picking.is_source_transfer_locked = bool(active_children)

    def write(self, vals):
        locked_valuation_fields = {
            "grand_total_value",
            "subtotal_before_vat",
            "receipt_vat_amount",
            "receipt_vat_rate",
            "total_picking_value",
        }
        source_transfer_protected_fields = {
            "grand_total_value",
            "subtotal_before_vat",
            "receipt_vat_amount",
            "receipt_vat_rate",
            "total_picking_value",
            "construction_project_id",
            "move_ids",
        }
        if not self.env.context.get("allow_done_valuation_update"):
            if locked_valuation_fields.intersection(vals.keys()):
                for picking in self:
                    if picking.state == "done":
                        raise UserError(
                            "Grand Total / VAT / Subtotal cannot be edited after validation. "
                            "Use 'Return to Edit' first if changes are required."
                        )
        if not self.env.context.get("allow_linked_record_edit"):
            if source_transfer_protected_fields.intersection(vals.keys()):
                for picking in self:
                    active_children = (
                        picking.child_transfer_ids | picking.child_issue_ids
                    ).filtered(lambda p: p.state != "cancel")
                    if active_children:
                        names = ", ".join(active_children.mapped("name"))
                        raise UserError(
                            f"Transfer / Receipt {picking.name} is linked to active transfer/issue "
                            f"record(s) ({names}) and cannot be edited. Return them to edit or delete them first."
                        )
        return super().write(vals)

    def unlink(self):
        linked_payments = self.mapped("source_payment_id")
        linked_transfers = self.mapped("source_transfer_picking_id") | self.mapped(
            "source_receipt_id"
        )
        moves_to_cleanup = self.mapped("receipt_move_id")
        for move in moves_to_cleanup:
            if move.state == "posted":
                try:
                    move.button_draft()
                    move.button_cancel()
                except Exception:
                    try:
                        reversal = move._reverse_moves(
                            default_values_list=[
                                {
                                    "date": fields.Date.context_today(self),
                                    "ref": f"Reversal of deleted {move.ref or move.name}",
                                }
                            ]
                        )
                        reversal.action_post()
                    except Exception:
                        pass
        res = super().unlink()
        if linked_payments:
            linked_payments._compute_withholding_and_balances()
            linked_payments._compute_lock_status()
        if linked_transfers:
            linked_transfers._compute_issue_balance()
            linked_transfers._compute_source_transfer_lock_status()
        return res

    def action_return_to_edit(self):
        for picking in self:
            if picking.state != "done":
                continue
            if picking.child_issue_ids.filtered(
                lambda p: p.state == "done"
            ) or picking.child_transfer_ids.filtered(lambda p: p.state == "done"):
                raise UserError(
                    "Cannot return this receipt to edit while child issues or project transfers are already Done."
                )

            if picking.receipt_move_id:
                move = picking.receipt_move_id
                if move.state == "posted":
                    try:
                        move.button_draft()
                        move.button_cancel()
                    except Exception:
                        try:
                            reversal = move._reverse_moves(
                                default_values_list=[
                                    {
                                        "date": fields.Date.context_today(self),
                                        "ref": f"Reversal of {move.ref or move.name}",
                                    }
                                ]
                            )
                            reversal.action_post()
                        except Exception as err:
                            raise UserError(
                                f"Unable to reverse/cancel posted journal entry {move.name}: {err}"
                            )
                picking.receipt_move_id = False

            picking.move_ids.write({"state": "draft"})
            picking.with_context(allow_done_valuation_update=True).write({"state": "draft"})
            if picking.source_payment_id:
                picking.source_payment_id._compute_withholding_and_balances()
                picking.source_payment_id._compute_lock_status()
            if picking.source_transfer_picking_id:
                picking.source_transfer_picking_id._compute_issue_balance()
                picking.source_transfer_picking_id._compute_source_transfer_lock_status()

    @api.constrains(
        "grand_total_value",
        "source_payment_id",
        "receipt_source_type",
        "state",
    )
    def _check_grand_total_not_exceeding_payment(self):
        for picking in self:
            if (
                picking.state != "cancel"
                and picking.receipt_source_type == "payment"
                and picking.source_payment_id
            ):
                payment = picking.source_payment_id
                grand_total = round(picking.grand_total_value or 0.0, 2)
                payment_cap = round(payment.amount or 0.0, 2)
                other_done_receipts = payment.receipt_ids.filtered(
                    lambda p: p.id != picking.id
                    and p.state == "done"
                    and p.picking_type_code == "incoming"
                )
                already_received = round(
                    sum(other_done_receipts.mapped("grand_total_value")), 2
                )
                max_allowed = max(round(payment_cap - already_received, 2), 0.0)
                if grand_total > max_allowed + 0.01:
                    raise ValidationError(
                        f"Receipt Grand Total ({grand_total:,.2f}) cannot exceed the "
                        f"total payment amount / available balance ({max_allowed:,.2f} "
                        f"out of {payment_cap:,.2f} on {payment.name})."
                    )

    @api.onchange("receipt_source_type")
    def _onchange_receipt_source_type(self):
        for picking in self:
            if picking.receipt_source_type == "payment":
                picking.source_transfer_picking_id = False
                picking.source_project_id = False
                if (
                    picking.source_payment_id
                    and picking.source_payment_id.construction_project_id
                ):
                    picking.construction_project_id = (
                        picking.source_payment_id.construction_project_id
                    )
            elif picking.receipt_source_type == "project_transfer":
                picking.source_payment_id = False
                if (
                    picking.source_transfer_picking_id
                    and picking.source_transfer_picking_id.construction_project_id
                ):
                    picking.source_project_id = (
                        picking.source_transfer_picking_id.construction_project_id
                    )
                if not picking.construction_project_id:
                    picking.construction_project_id = picking._default_user_project()
            picking._compute_receipt_totals()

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
                if not picking.move_ids and not picking.subtotal_before_vat:
                    picking.subtotal_before_vat = 0.0
            picking._compute_receipt_totals()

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
            picking._compute_receipt_totals()

    @api.onchange("receipt_vat_rate", "subtotal_before_vat", "move_ids")
    def _onchange_receipt_vat_and_subtotal(self):
        for picking in self:
            picking._compute_receipt_totals()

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
            elif picking.receipt_source_type == "project_transfer":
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
        "receipt_vat_rate",
        "subtotal_before_vat",
    )
    def _compute_receipt_totals(self):
        for picking in self:
            has_priced_lines = any(
                (m._effective_qty() or 0.0) > 0 and (m.unit_purchase_price or 0.0) > 0
                for m in picking.move_ids
            )
            if picking.move_ids and (
                has_priced_lines
                or any((m._effective_qty() or 0.0) > 0 for m in picking.move_ids)
            ):
                subtotal = round(sum(picking.move_ids.mapped("line_total_value")), 2)
            else:
                subtotal = round(picking.subtotal_before_vat or 0.0, 2)

            vat_pct = float(picking.receipt_vat_rate or 0) / 100.0
            vat_amt = round(subtotal * vat_pct, 2)
            grand_tot = round(subtotal + vat_amt, 2)
            picking.subtotal_before_vat = subtotal
            picking.receipt_vat_amount = vat_amt
            picking.grand_total_value = grand_tot

    @api.depends("move_ids.product_uom_qty", "move_ids.quantity")
    def _compute_total_transferred_qty(self):
        for picking in self:
            picking.total_transferred_qty = sum(
                m._effective_qty() for m in picking.move_ids
            )

    @api.depends(
        "grand_total_value",
        "child_issue_ids.state",
        "child_issue_ids.grand_total_value",
        "child_transfer_ids.state",
        "child_transfer_ids.grand_total_value",
    )
    def _compute_issue_balance(self):
        for picking in self:
            done_issues = picking.child_issue_ids.filtered(lambda p: p.state == "done")
            done_transfers = picking.child_transfer_ids.filtered(
                lambda p: p.state == "done"
            )
            issued = round(sum(done_issues.mapped("grand_total_value")), 2)
            transferred = round(sum(done_transfers.mapped("grand_total_value")), 2)
            picking.issued_value = issued
            picking.transferred_out_value = transferred
            picking.remaining_balance_value = max(
                round((picking.grand_total_value or 0.0) - issued - transferred, 2),
                0.0,
            )

    def _post_receipt_or_transfer_move(self):
        for picking in self:
            if picking.state != "done" or picking.receipt_move_id:
                continue

            amount = round(picking.grand_total_value or 0.0, 2)
            if amount <= 0:
                continue

            qty_total = picking.total_transferred_qty or 0.0
            qty_label = f" ({qty_total:g} QTY)" if qty_total else ""

            if (
                picking.receipt_source_type == "payment"
                and picking.picking_type_code == "incoming"
                and picking.source_payment_id
            ):
                payment = picking.source_payment_id
                if not payment.is_construction_material:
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
                    proj_label = (
                        picking.construction_project_id.name
                        if picking.construction_project_id
                        else "Store"
                    )
                    move = self.env["account.move"].create(
                        {
                            "journal_id": journal.id,
                            "date": picking.delivery_date
                            or fields.Date.context_today(self),
                            "ref": f"{picking.name} - {proj_label}",
                            "line_ids": [
                                (
                                    0,
                                    0,
                                    {
                                        "name": f"Stock Receipt Debit - {proj_label}{qty_label} ({picking.name})",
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
                                        "name": f"Advance / Balance Settlement - {holder_label} ({picking.name})",
                                        "account_id": adv_acc.id,
                                        "partner_id": payment.partner_id.id,
                                        "debit": 0.0,
                                        "credit": amount,
                                    },
                                ),
                            ],
                        }
                    )
                    move.action_post()
                    picking.receipt_move_id = move.id

            elif picking.receipt_source_type == "project_transfer":
                src_payment = (
                    picking.source_transfer_picking_id.source_payment_id
                    if picking.source_transfer_picking_id
                    else False
                )
                sender_proj = (
                    picking.source_project_id
                    or (
                        picking.source_transfer_picking_id.construction_project_id
                        if picking.source_transfer_picking_id
                        else False
                    )
                )
                receiver_proj = picking.construction_project_id
                sender_label = sender_proj.name if sender_proj else "Sender Project"
                receiver_label = (
                    receiver_proj.name if receiver_proj else "Receiver Project"
                )

                receiver_acc = (
                    src_payment.stock_debit_account_id
                    if src_payment and src_payment.stock_debit_account_id
                    else self.env["account.payment"]._find_default_account(
                        codes=["1411", "1030", "1105"],
                        keywords=["construction material", "material", "inventory", "stock"],
                        account_types=["asset_current", "expense"],
                    )
                )
                sender_acc = (
                    src_payment.employee_advance_account_id
                    if src_payment and src_payment.employee_advance_account_id
                    else receiver_acc
                )
                journal = (
                    src_payment.journal_id
                    if src_payment and src_payment.journal_id
                    else self.env["account.journal"].search(
                        [("type", "in", ("general", "bank", "cash"))], limit=1
                    )
                )
                if receiver_acc and sender_acc and journal:
                    move = self.env["account.move"].create(
                        {
                            "journal_id": journal.id,
                            "date": picking.delivery_date
                            or fields.Date.context_today(self),
                            "ref": f"Transfer {picking.name}: {sender_label} -> {receiver_label}",
                            "line_ids": [
                                (
                                    0,
                                    0,
                                    {
                                        "name": f"Transfer Debit to {receiver_label}{qty_label} (From {sender_label})",
                                        "account_id": receiver_acc.id,
                                        "partner_id": picking.partner_id.id,
                                        "debit": amount,
                                        "credit": 0.0,
                                    },
                                ),
                                (
                                    0,
                                    0,
                                    {
                                        "name": f"Transfer Credit from {sender_label}{qty_label} (To {receiver_label})",
                                        "account_id": sender_acc.id,
                                        "partner_id": picking.partner_id.id,
                                        "debit": 0.0,
                                        "credit": amount,
                                    },
                                ),
                            ],
                        }
                    )
                    move.action_post()
                    picking.receipt_move_id = move.id

    def _action_done(self):
        self._check_grand_total_not_exceeding_payment()
        res = super()._action_done()
        self.with_context(allow_done_valuation_update=True)._compute_receipt_totals()
        self._compute_total_transferred_qty()
        self.mapped("source_payment_id")._compute_withholding_and_balances()
        self.mapped("source_payment_id")._compute_lock_status()
        self.mapped("source_transfer_picking_id")._compute_issue_balance()
        self.mapped("source_transfer_picking_id")._compute_source_transfer_lock_status()
        self._post_receipt_or_transfer_move()
        return res


class StockMove(models.Model):
    _inherit = "stock.move"

    unit_purchase_price = fields.Monetary(
        string="Unit Price (Before VAT)",
        currency_field="currency_id",
    )
    line_total_value = fields.Monetary(
        string="Line Subtotal",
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
        if self.quantity and self.quantity > 0:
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
