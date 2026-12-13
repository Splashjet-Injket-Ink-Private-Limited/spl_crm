frappe.listview_settings["Campaign Maker"] = {
	add_fields: ["status", "objective_id"],
	get_indicator(doc) {
		const color = { Draft: "orange", Locked: "green", Closed: "gray" }[doc.status] || "blue";
		return [__(doc.status), color, "status,=," + doc.status];
	},
};
