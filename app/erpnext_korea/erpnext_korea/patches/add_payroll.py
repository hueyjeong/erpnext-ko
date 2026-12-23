from erpnext_korea.install import add_insurance_rates
from erpnext_korea.payroll import setup


def execute():
	add_insurance_rates()
	setup()
