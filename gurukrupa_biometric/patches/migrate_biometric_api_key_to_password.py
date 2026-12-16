import frappe
from frappe.utils.password import set_encrypted_password


def execute():
	"""Move the plain text Biometric API key into the encrypted password store."""
	api_key = frappe.db.get_value(
		"Singles",
		{"doctype": "Biometric Settings", "field": "biometric_api_key"},
		"value",
		order_by=None,
	)

	if not api_key or set(api_key) == {"*"}:
		return

	set_encrypted_password("Biometric Settings", "Biometric Settings", api_key, "biometric_api_key")
	frappe.db.set_single_value("Biometric Settings", "biometric_api_key", "*" * len(api_key))
