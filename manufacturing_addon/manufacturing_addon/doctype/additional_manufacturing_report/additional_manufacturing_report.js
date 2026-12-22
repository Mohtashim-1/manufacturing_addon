(() => {
    const CARTON = "Carton";

    function highlight_new_quantity() {
    	if (document.getElementById("amr-new-quantity-highlight")) return;
    	const style = document.createElement("style");
    	style.id = "amr-new-quantity-highlight";
    	style.textContent = `
    		[data-fieldname="items"] .grid-heading-row .grid-static-col[data-fieldname="qty"],
    		[data-fieldname="items"] .grid-body .grid-static-col[data-fieldname="qty"],
    		[data-fieldname="items"] .grid-row .grid-static-col[data-fieldname="qty"] {
    			background: #fef3c7 !important;
    			border-left: 2px solid #f59e0b !important;
    			border-right: 2px solid #f59e0b !important;
    		}
    		[data-fieldname="items"] .grid-heading-row .grid-static-col[data-fieldname="qty"] .static-area {
    			color: #92400e !important;
    			font-weight: 700 !important;
    		}
    		[data-fieldname="items"] .grid-body .grid-static-col[data-fieldname="qty"] .static-area,
    		[data-fieldname="items"] .grid-row .grid-static-col[data-fieldname="qty"] input {
    			font-weight: 700 !important;
    			color: #78350f !important;
    		}
    		[data-fieldname="items"] .grid-row:hover .grid-static-col[data-fieldname="qty"] {
    			background: #fde68a !important;
    		}
    	`;
    	document.head.appendChild(style);
    }


    frappe.ui.form.on("Additional Manufacturing Report", {
        setup(frm) {
            frm.set_query("style", () => ({ filters: { operation: frm.doc.operation || "" } }));
            frm.set_query("style", "cartons", () => ({ filters: { is_carton_style: 1 } }));
        },
        refresh(frm) {
            highlight_new_quantity();
            render_article_wise_summary(frm);
        },
        date(frm) {
            refresh_carton_rates(frm);
        },
        order_sheet(frm) {
            refresh_carton_rates(frm);
            frm.clear_table("items");
            frm.clear_table("carton_allocation");
            frm.refresh_fields(["items", "carton_allocation"]);
            if (frm.doc.order_sheet && frm.doc.operation === CARTON) frm.events.get_data(frm);
            render_article_wise_summary(frm);
        },
        async operation(frm) {
            await frm.set_value({ style: null, rate: 0 });
            if (frm.doc.operation === CARTON) {
                frm.clear_table("items");
                frm.refresh_field("items");
                render_article_wise_summary(frm);
                if (frm.doc.order_sheet) await frm.events.get_data(frm);
            } else if ((frm.doc.items || []).length) {
                await frm.events.get_data(frm);
            }
        },
        async style(frm) {
            const style = frm.doc.style;
            if (!style) return;
            const { message } = await frappe.db.get_value("Style", style, "default_rate");
            if (style === frm.doc.style) await frm.set_value("rate", message?.default_rate || 0);
        },
        get_data(frm) {
            if (!frm.doc.operation || !frm.doc.order_sheet) {
                frappe.msgprint(__("Select a Type and an Order Sheet first."));
                return;
            }
            return frm.call({
                method: "get_data1",
                doc: frm.doc,
                freeze: true,
                freeze_message: __("Fetching data from Order Sheet..."),
            }).then(() => {
                frm.refresh_fields();
                frm.dirty();
                render_article_wise_summary(frm);
            });
        },
    });

    frappe.ui.form.on("Additional Manufacturing Report Item", {
        qty(frm, cdt, cdn) {
            const row = locals[cdt][cdn];
            const total = flt_local(row.previous_qty) + flt_local(row.qty);
            const plan = flt_local(row.planned_qty);
            const order = flt_local(row.order_qty) * flt_local(row.pcs);
            frappe.model.set_value(cdt, cdn, {
                total_copy1: total,
                planned_percentage_copy: plan ? total / plan * 100 : 0,
                qty_percentage_copy: order ? total / order * 100 : 0,
                percentage_copy: order ? total / order * 100 : 0,
            });
            const ready = (frm.doc.items || []).reduce(
                (sum, line) => sum + flt_local(line.previous_qty) + flt_local(line.qty), 0
            );
            frm.set_value({ ready_qty: ready, percentage: frm.doc.ordered_qty ? ready / frm.doc.ordered_qty * 100 : 0 });
            if (total > plan && flt_local(row.qty) > 0) {
                frappe.show_alert({ message: __("New Qty exceeds the remaining planned quantity."), indicator: "orange" });
            }
            render_article_wise_summary(frm);
        },
        items_remove(frm) {
            render_article_wise_summary(frm);
        },
    });

    frappe.ui.form.on("Additional Manufacturing Carton", {
        style(frm, cdt, cdn) {
            return fetch_carton_rate(frm, locals[cdt][cdn]);
        },
        qty: update_cartons,
        rate: update_cartons,
        cartons_remove: update_cartons,
    });

    async function fetch_carton_rate(frm, row) {
        const style = row.style;
        if (!style) return;
        const { message: rate } = await frappe.call({
            method: "manufacturing_addon.manufacturing_addon.doctype.additional_manufacturing_report.additional_manufacturing_report.get_carton_style_rate",
            args: { style, order_sheet: frm.doc.order_sheet, date: frm.doc.date },
        });
        if (row.style === style) await frappe.model.set_value(row.doctype, row.name, "rate", rate || 0);
    }

    function refresh_carton_rates(frm) {
        if (frm.doc.operation !== CARTON) return;
        for (const row of frm.doc.cartons || []) fetch_carton_rate(frm, row);
    }

    function update_cartons(frm, cdt, cdn) {
        const row = cdt && cdn && locals[cdt] && locals[cdt][cdn];
        if (row) frappe.model.set_value(cdt, cdn, "amount", flt_local(row.qty) * flt_local(row.rate));
        let total_cartons = 0;
        let total_amount = 0;
        for (const line of frm.doc.cartons || []) {
            total_cartons += flt_local(line.qty);
            total_amount += flt_local(line.qty) * flt_local(line.rate);
        }
        frm.set_value({ total_cartons, total_carton_amount: total_amount });

        // Preview the allocation by Order Qty; the server recalculates it on save.
        const lines = frm.doc.carton_allocation || [];
        const total_qty = lines.reduce((sum, line) => sum + flt_local(line.qty), 0);
        for (const line of lines) {
            line.allocated_amount = total_qty ? total_amount * flt_local(line.qty) / total_qty : 0;
            line.cost_per_unit = flt_local(line.qty) ? line.allocated_amount / flt_local(line.qty) : 0;
        }
        frm.refresh_field("carton_allocation");
    }

    function render_article_wise_summary(frm) {
        const wrapper = frm.fields_dict.article_wise_report && frm.fields_dict.article_wise_report.$wrapper;
        if (!wrapper) return;

        const rows = frm.doc.items || [];
        if (!rows.length) {
            wrapper.html(
                `<div class="text-muted" style="padding:12px;">${__("No rows available for article-wise summary.")}</div>`
            );
            return;
        }

        const grouped = {};
        for (const row of rows) {
            const article = (row.article || row.so_item || __("Unspecified")).trim();
            if (!grouped[article]) {
                grouped[article] = {
                    article,
                    order_qty: 0,
                    planned_qty: 0,
                    finished_cutting_qty: 0,
                    cutting_qty: 0,
                    total_till_now: 0,
                };
            }
            grouped[article].order_qty += flt_local(row.order_qty);
            grouped[article].planned_qty += flt_local(row.planned_qty);
            grouped[article].finished_cutting_qty += flt_local(row.previous_qty);
            grouped[article].cutting_qty += flt_local(row.qty);
            grouped[article].total_till_now += flt_local(row.previous_qty) + flt_local(row.qty);
        }

        const list = Object.values(grouped).sort((a, b) => a.article.localeCompare(b.article));
        const grand = list.reduce(
            (acc, r) => {
                acc.order_qty += r.order_qty;
                acc.planned_qty += r.planned_qty;
                acc.finished_cutting_qty += r.finished_cutting_qty;
                acc.cutting_qty += r.cutting_qty;
                acc.total_till_now += r.total_till_now;
                return acc;
            },
            { order_qty: 0, planned_qty: 0, finished_cutting_qty: 0, cutting_qty: 0, total_till_now: 0 }
        );

        const html = `
            <div style="margin-top:8px;">
                <div class="text-muted small" style="margin-bottom:8px;">
                    ${__("Article-wise totals")}
                </div>
                <div class="table-responsive">
                    <table class="table table-bordered table-sm" style="margin-bottom:0;">
                        <thead>
                            <tr>
                                <th>${__("Article")}</th>
                                <th class="text-right">${__("Order Qty")}</th>
                                <th class="text-right">${__("Planned Qty")}</th>
                                <th class="text-right">${__("Total Completed")}</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${list
                                .map(
                                    (r) => `
                                <tr>
                                    <td>${frappe.utils.escape_html(r.article)}</td>
                                    <td class="text-right">${fmt_num(r.order_qty)}</td>
                                    <td class="text-right">${fmt_num(r.planned_qty)}</td>
                                    <td class="text-right"><b>${fmt_num(r.total_till_now)}</b></td>
                                </tr>`
                                )
                                .join("")}
                            <tr style="background:#f8f9fa;font-weight:600;">
                                <td>${__("Grand Total")}</td>
                                <td class="text-right">${fmt_num(grand.order_qty)}</td>
                                <td class="text-right">${fmt_num(grand.planned_qty)}</td>
                                <td class="text-right">${fmt_num(grand.total_till_now)}</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            </div>
        `;

        wrapper.html(html);
    }

    function flt_local(value) {
        const n = Number(value);
        return Number.isFinite(n) ? n : 0;
    }

    function fmt_num(value) {
        return flt_local(value).toLocaleString("en-US", { maximumFractionDigits: 2 });
    }
})();
