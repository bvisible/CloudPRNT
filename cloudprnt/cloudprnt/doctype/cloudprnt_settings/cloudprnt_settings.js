// Copyright (c) 2024, Neoffice and contributors
// For license information, please see license.txt

const SETTINGS_METHODS = "cloudprnt.cloudprnt.doctype.cloudprnt_settings.cloudprnt_settings";

frappe.ui.form.on("CloudPRNT Settings", {
	onload(frm) {
		sync_default_printer(frm);
	},
	refresh(frm) {
		sync_default_printer(frm);
		frm.set_intro(
			__("Printers are configured with their own credentials: use Add a printer, then follow the steps it shows."),
			"blue"
		);
		const group = __("Printers");
		frm.add_custom_button(__("Add a printer"), () => add_printer(frm), group);
		frm.add_custom_button(__("Printer credentials"), () => renew_credentials(frm), group);
		frm.add_custom_button(__("Detected printers"), () => show_detected(frm), group);
		frm.add_custom_button(__("Test print"), () => test_print(frm), group);
		frm.add_custom_button(__("Open the cash drawer"), () => open_drawer(frm), group);
	},
});

// Frappe triggers the events of a table on the doctype of its ROWS, not on the form's: a deleted row empties the default
// printer when it was the default, and a label that is typed shows in the choice.
frappe.ui.form.on("CloudPRNT Printers", {
	printers_remove(frm) {
		sync_default_printer(frm);
	},
	label(frm) {
		sync_default_printer(frm);
	},
});

// The default printer is a choice among the printers of the table, empty when none is left: a row that is
// deleted takes its name out of the choice, so the field never keeps the name of a row that is gone.
// A row not saved yet has no name the server knows: it cannot be chosen before the first save.
function sync_default_printer(frm) {
	const saved = (frm.doc.printers || []).filter((row) => !row.__islocal);
	const options = [{ label: "", value: "" }, ...saved.map((row) => ({
		label: frappe.utils.escape_html(row.label || row.mac_address || ""),
		value: row.name,
	}))];
	frm.set_df_property("default_printer", "options", options);
	if (frm.doc.default_printer && !saved.some((row) => row.name === frm.doc.default_printer)) {
		frm.set_value("default_printer", "");
	}
	frm.refresh_field("default_printer");
}

// A label is the user's text and a Select option's label is inserted as HTML: it is escaped.
function printer_options(frm) {
	return (frm.doc.printers || []).map((row) => ({
		label: frappe.utils.escape_html(row.label || row.mac_address || ""),
		value: row.name,
	}));
}

// An alert inserts its message as HTML, and the server's message names the printer by its label: it is escaped.
function show_message(message, indicator) {
	frappe.show_alert({ message: frappe.utils.escape_html(message || ""), indicator }, 5);
}

function pick_printer(frm, title, action_label, extra_fields, action) {
	const options = printer_options(frm);
	if (!options.length) {
		frappe.msgprint(__("Add a printer first."));
		return;
	}
	const dialog = new frappe.ui.Dialog({
		title,
		fields: [
			{
				fieldname: "printer",
				fieldtype: "Select",
				label: __("Printer"),
				options,
				reqd: 1,
				default: frm.doc.default_printer || options[0].value,
			},
			...(extra_fields || []),
		],
		primary_action_label: action_label,
		primary_action(values) {
			dialog.hide();
			action(values);
		},
	});
	dialog.show();
}

function add_printer(frm) {
	frappe.prompt(
		[{ fieldname: "label", fieldtype: "Data", label: __("Printer label"), reqd: 1, description: __("For example: Till 1") }],
		(values) => {
			frappe.call({
				method: `${SETTINGS_METHODS}.pair_printer`,
				args: { label: values.label },
				freeze: true,
				callback(r) {
					frm.reload_doc();
					if (r.message) show_credentials(r.message);
				},
			});
		},
		__("Add a printer"),
		__("Create")
	);
}

function renew_credentials(frm) {
	pick_printer(frm, __("Printer credentials"), __("Issue new credentials"), [
		{
			fieldtype: "HTML",
			options: `<p class="text-muted">${__(
				"The printer stops printing until it is configured with the new credentials."
			)}</p>`,
		},
	], (values) => {
		frappe.call({
			method: `${SETTINGS_METHODS}.pair_printer`,
			args: { printer: values.printer },
			freeze: true,
			callback(r) {
				frm.reload_doc();
				if (r.message) show_credentials(r.message);
			},
		});
	});
}

function show_credentials(credentials) {
	const dialog = new frappe.ui.Dialog({
		title: __("Configure the printer"),
		size: "large",
		fields: [
			{
				fieldtype: "HTML",
				options: `<p>${__(
					"From a computer on the same network as the printer, run this command. It finds the printer, asks for its administrator password and configures it:"
				)}</p>`,
			},
			{ fieldname: "setup_command", fieldtype: "Code", label: __("Command"), read_only: 1 },
			{
				fieldtype: "HTML",
				options: `<p>${__(
					"Or open the printer's web page (its IP address in a browser), sign in, open CloudPRNT and enter these three values, then Save and restart the printer:"
				)}</p>`,
			},
			{ fieldname: "url", fieldtype: "Data", label: __("Server URL"), read_only: 1 },
			{ fieldname: "user", fieldtype: "Data", label: __("User Name"), read_only: 1 },
			{ fieldname: "password", fieldtype: "Data", label: __("Password"), read_only: 1 },
			{
				fieldtype: "HTML",
				options: `<p class="text-muted">${__(
					"The password is shown only now. Once the printer signs in, it prints a ticket saying it is connected, and its model and paper width appear here by themselves."
				)}</p>`,
			},
		],
		primary_action_label: __("Done"),
		primary_action() {
			dialog.hide();
		},
	});
	dialog.set_values(credentials);
	dialog.show();
}

function show_detected(frm) {
	frappe.call({
		method: "cloudprnt.printer_discovery.get_discovered_printers",
		callback(r) {
			const printers = (r.message && r.message.printers) || [];
			if (!printers.length) {
				frappe.msgprint({
					title: __("Detected printers"),
					indicator: "blue",
					message: __("No printer reached this site without credentials in the last day."),
				});
				return;
			}
			const rows = printers
				.map(
					(p) => `<tr>
						<td><code>${frappe.utils.escape_html(p.mac_address)}</code></td>
						<td>${frappe.utils.escape_html(p.ip_address || "")}</td>
						<td>${frappe.utils.escape_html(p.configured_as || __("Not configured"))}</td>
						<td>${p.signed_in_as ? __("Wrong credentials") : __("No credentials")}</td>
						<td>${frappe.datetime.comment_when(p.last_seen)}</td>
					</tr>`
				)
				.join("");
			frappe.msgprint({
				title: __("Detected printers"),
				indicator: "orange",
				message: `<p>${__(
					"These printers poll this site without valid credentials. Add a printer, or issue its credentials again, then configure it with them."
				)}</p>
				<table class="table table-bordered"><thead><tr>
					<th>${__("MAC Address")}</th><th>${__("IP Address")}</th><th>${__("Printer")}</th>
					<th>${__("Problem")}</th><th>${__("Last Seen")}</th>
				</tr></thead><tbody>${rows}</tbody></table>`,
			});
		},
	});
}

function test_print(frm) {
	pick_printer(frm, __("Test print"), __("Print"), [
		{ fieldname: "test_text", fieldtype: "Small Text", label: __("Text"), default: __("CloudPRNT print test") },
		{ fieldname: "image_link", fieldtype: "Data", label: __("Image link"), description: __("Optional: the URL of an image to print") },
	], (values) => {
		frappe.call({
			method: `${SETTINGS_METHODS}.test_print`,
			args: values,
			callback(r) {
				const ok = r.message && r.message.success;
				show_message(r.message && r.message.message, ok ? "green" : "red");
			},
		});
	});
}

function open_drawer(frm) {
	// A Star printer drives two drawers through its one socket: the second can be tried before a mode of payment is set.
	const drawers = [{ label: __("Drawer 1"), value: "1" }, { label: __("Drawer 2"), value: "2" }];
	pick_printer(frm, __("Open the cash drawer"), __("Open"), [
		{ fieldname: "drawer_no", fieldtype: "Select", label: __("Drawer"), options: drawers, reqd: 1, default: "1" },
	], (values) => {
		frappe.call({
			method: "cloudprnt.api.open_cash_drawer",
			args: { printer: values.printer, drawer_no: values.drawer_no },
			callback(r) {
				if (r.message) show_message(r.message.message, "green");
			},
		});
	});
}
