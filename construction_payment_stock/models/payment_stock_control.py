class StockPicking(models.Model):
    _inherit = "stock.picking"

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
        string="Construction Project",
        compute="_compute_from_source",
        store=True,
        readonly=False,
        recursive=True,
    )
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
        string="Total Picking Value",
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
            elif picking.receipt_source_type == "project_transfer":
                picking.source_payment_id = False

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
                if src.construction_project_id and not picking.source_project_id:
                    picking.source_project_id = src.construction_project_id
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
                and picking.source_transfer_picking_id
                and picking.source_transfer_picking_id.construction_project_id
                and not picking.source_project_id
            ):
                picking.source_project_id = (
                    picking.source_transfer_picking_id.construction_project_id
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
                    "date": fields.Date.context_today(self),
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
