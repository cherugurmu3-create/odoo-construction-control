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
                # Cap against gross payment amount (e.g. 30,000.00), not net check after WHT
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
