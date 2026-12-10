# # Copyright (c) 2019, Frappe Technologies Pvt. Ltd. and contributors
# # For license information, please see license.txt

from datetime import datetime, timedelta
from itertools import groupby

import frappe
import requests
from frappe.query_builder import Order
from frappe.query_builder.functions import Date
from frappe.utils import cint, get_datetime
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings


@frappe.whitelist()
def fetch_and_save_biometric_data():
	today_date = datetime.now().date()
	settings = frappe.get_cached_doc("Biometric Settings", "Biometric Settings")

	if cint(settings.manual):
		from_date = settings.from_date
		to_date =  settings.to_date
		formatted_from_date = frappe.utils.formatdate(from_date, "ddMMyyyy")
		formatted_to_date = frappe.utils.formatdate(to_date, "ddMMyyyy")
	else:
		old_date = today_date - timedelta(days=cint(settings.day_threshold))
		from_date = today_date - timedelta(days=cint(settings.day_threshold))
		to_date = today_date

		formatted_from_date = old_date.strftime("%d%m%Y")
		formatted_to_date = today_date.strftime("%d%m%Y")
		
	# check employee checkin for given date
	exist_emp_name = []
	checkin_from_date = frappe.utils.formatdate(from_date, "yyyy-mm-dd")
	checkin_to_date = frappe.utils.formatdate(to_date, "yyyy-mm-dd")

	EmployeeCheckin = frappe.qb.DocType("Employee Checkin")
	checkin_doc = (
		frappe.qb.from_(EmployeeCheckin)
		.select(EmployeeCheckin.employee, EmployeeCheckin.time)
		.where(Date(EmployeeCheckin.time).between(checkin_from_date, checkin_to_date))
	).run(as_dict=True)
	if checkin_doc:
		for k in checkin_doc:
			exist_emp_name.append(f'{k["employee"]}/{k["time"]}')
	
	# fetch api url and api key from Biometric Settings
	url = f"{settings.biometric_api};date-range={formatted_from_date}-{formatted_to_date}"
		
	api_key = frappe.db.get_value('Biometric Settings','Biometric Settings','biometric_api_key')
	
	# Prepare request parameters
	payload = {}
	headers = {
		'Authorization': api_key,
		'Cookie': 'ASP.NET_SessionId=4t2hfqzatrgd4akbdje2xjr4'
	}
	
	try:
		# Send GET request to the API
		response = requests.request("GET", url, headers=headers, data=payload)
	
		# Check if the request was successful (status code 200)
		if response.status_code == 200:
			# Parse the response JSON
			data = response.json()["event-ta"]

			for log in data:
				skip = validate_time_threshold(log, checkin_from_date, checkin_to_date)
				if skip:
					continue
					
				employee_code = log['userid']
				serial_number = log['device_name']
				original_datetime = datetime.strptime(log['edatetime_e'], "%d/%m/%Y %H:%M")
				
				# Convert datetime object to desired format
				log_date = original_datetime.strftime("%Y-%m-%d %H:%M")
				final_log_date = original_datetime.strftime("%Y-%m-%d %H:%M")
				unique_id = log['indexno']				
				
				employee_name = frappe.db.get_value('Employee',{'attendance_device_id':employee_code,'status':'Active'},'name')
				if employee_name == None:
					continue

				if exist_emp_name:
					if f'{employee_name}/{log_date}' in exist_emp_name:
						continue

				shift_det = get_employee_shift_timings(employee_name, get_datetime(log_date), True)[1]
				
				if get_datetime(log_date) > shift_det.actual_start and get_datetime(log_date) < shift_det.actual_end:
					same_day_checkin = (
						frappe.qb.from_(EmployeeCheckin)
						.select(EmployeeCheckin.log_type)
						.where(EmployeeCheckin.employee == employee_name)
						.where(Date(EmployeeCheckin.time) == log_date.split(" ")[0])
						.limit(1)
					).run(as_dict=True)
					if not same_day_checkin:
						log_type = 'IN'
					else:
						employee_chekin_data = (
							frappe.qb.from_(EmployeeCheckin)
							.select(EmployeeCheckin.log_type)
							.where(EmployeeCheckin.employee == employee_name)
							.where(EmployeeCheckin.time < log_date)
							.orderby(EmployeeCheckin.time, order=Order.desc)
							.limit(1)
						).run(as_dict=True)

						if len(employee_chekin_data) == 0: log_type = 'IN'
						else:
							if employee_chekin_data[0]['log_type'] == 'IN':
								log_type = 'OUT'
							else:
								log_type = 'IN'
				else:
					log_type = 'IN'

				emp_data = frappe.get_doc({
					"doctype": "Employee Checkin",
					"employee": employee_name,
					"time":str(final_log_date),
					"device_id":f"{serial_number}",
					"source":"Biometric",
					"log_type": log_type,
					"custom_unique_id": unique_id
				})
				emp_data.insert()
			return 'ok'
		else:
			frappe.log_error(frappe.get_traceback(),f"Response code is: {response.status_code}. Check URL")
	except requests.exceptions.RequestException as e:
		frappe.log_error(frappe.get_traceback(),e)
	

@frappe.whitelist()
def validate_data():
	checkin_emp_data = []
	
	checkin_data = frappe.db.get_list('Employee Checkin',fields=['employee','time'])
	for i in checkin_data:
		checkin_emp_data.append(f'{i["employee"]}/{i["time"]}')
	
	session = requests.Session()
	aws_api = frappe.db.get_value('Biometric Settings','Biometric Settings','aws_api')
	response = session.get(f'http://{aws_api}')
	data_list = response.json()

	for j in data_list[:]:
		employee_name = frappe.db.get_value('Employee',{'attendance_device_id':j['punch_id']},'name')
		datetime_obj = datetime.strptime(j['log_time'],'%a, %d %b %Y %H:%M:%S GMT')

		if employee_name == None:
			frappe.log_error(f'Employee Not Found for this punch ID {j["punch_id"]}')
			continue
		
		if f'{employee_name}/{datetime.strftime(datetime_obj,"%Y-%m-%d %H:%M")}' not in checkin_emp_data:
			frappe.log_error(f'Missing Data for {employee_name} of this time {datetime.strftime(datetime_obj,"%Y-%m-%d %H:%M")}')


def validate_time_threshold(log, checkin_from_date, checkin_to_date):
	time_threshold = frappe.db.get_value('Biometric Settings','Biometric Settings','time_threshold')
	employee = frappe.db.get_value("Employee",{"attendance_device_id":log["userid"],"status": "Active"},"name")
	if employee:
		EmployeeCheckin = frappe.qb.DocType("Employee Checkin")
		last_punch = (
			frappe.qb.from_(EmployeeCheckin)
			.select(EmployeeCheckin.time)
			.where(EmployeeCheckin.employee == employee)
			.where(Date(EmployeeCheckin.time).between(checkin_from_date, checkin_to_date))
			.orderby(EmployeeCheckin.time, order=Order.desc)
			.limit(1)
		).run(as_dict=True)
	
		if last_punch:
			try:
				date_object = datetime.strptime(log['edatetime_e'], "%d/%m/%Y %H:%M")
				diff = date_object - last_punch[0]['time']

				if diff.total_seconds()<=float(time_threshold):
					return True
			except Exception as e:
				frappe.log_error(frappe.get_traceback(), f"Error in validate_time_threshold: {e}")
				return True  # Safer to skip if any error occurs

		return False
		
@frappe.whitelist()
def set_skip_attendance():
	today_date = datetime.now().date()
	manual = int(frappe.db.get_value("Biometric Settings","Biometric Settings","manual"))
	if manual:
		from_date = frappe.db.get_value("Biometric Settings","Biometric Settings","from_date")
		to_date = frappe.db.get_value("Biometric Settings","Biometric Settings","to_date")
		formatted_from_date = frappe.utils.formatdate(from_date, "yyyy-MM-dd")
		formatted_to_date = frappe.utils.formatdate(to_date, "yyyy-MM-dd")
	else:
		day_threshold = int(frappe.db.get_value("Biometric Settings","Biometric Settings","day_threshold"))
		today_date = datetime.now().date()
		formatted_to_date = today_date.strftime("%Y-%m-%d")
		old_date = today_date - timedelta(days=day_threshold)
		formatted_from_date = old_date.strftime("%Y-%m-%d")

	logs = get_employee_checkins(formatted_from_date,formatted_to_date)

	group_key = lambda x: (x["employee"], x["time"], x["name"])  # noqa
	for key, group in groupby(sorted(logs, key=group_key), key=group_key):
		emp_checkin = key[2]
		attendance_date = key[1].date()
		employee = key[0]
		
		attendance = get_marked_attendance_dates_between(employee, attendance_date)

		if emp_checkin and attendance:
			frappe.db.set_value("Employee Checkin",emp_checkin,"skip_auto_attendance",0)
			frappe.db.set_value("Attendance",attendance,"docstatus", 2)

@frappe.whitelist()
def set_skip_attendance_check():
	settings = frappe.db.get_value(
		"Biometric Settings",
		"Biometric Settings",
		["manual", "from_date", "to_date", "day_threshold"],
		as_dict=True
	)

	today = datetime.now().date()

	# Determine from/to date range
	if int(settings.manual):
		from_date = settings.from_date
		to_date = settings.to_date
	else:
		day_threshold = int(settings.day_threshold)
		to_date = today
		from_date = today - timedelta(days=day_threshold)

	logs = get_employee_checkins(from_date, to_date)
	if not logs:
		return

	submitted_attendance = get_submitted_attendance_map(logs, from_date, to_date)

	cancelled_attendance = set()
	failed_attendance = set()
	for attendance in set(submitted_attendance.values()):
		try:
			frappe.get_doc("Attendance", attendance).cancel()
			cancelled_attendance.add(attendance)
		except Exception:
			failed_attendance.add(attendance)
			frappe.log_error(
				title="Skip Attendance Check - Attendance cancel failed",
				message=frappe.get_traceback(),
			)

	checkins_to_reset = []
	checkins_to_unlink = []
	for log in logs:
		day_attendance = submitted_attendance.get((log.employee, log.time.date()))
		if day_attendance in failed_attendance:
			# Keep the skip flag so the next run retries this check-in.
			continue

		checkins_to_reset.append(log.name)
		if log.attendance and (
			log.attendance in cancelled_attendance or log.attendance_docstatus == 2
		):
			checkins_to_unlink.append(log.name)

	if checkins_to_reset:
		frappe.db.set_value(
			"Employee Checkin", {"name": ("in", checkins_to_reset)}, "skip_auto_attendance", 0
		)
	if checkins_to_unlink:
		frappe.db.set_value("Employee Checkin", {"name": ("in", checkins_to_unlink)}, "attendance", None)

	frappe.db.commit()


def get_submitted_attendance_map(logs, from_date, to_date):
	"""Return {(employee, attendance_date): attendance name} of submitted Attendance for the given check-ins."""
	employees = list({log.employee for log in logs})
	checkin_days = {(log.employee, log.time.date()) for log in logs}

	attendance_records = frappe.get_all(
		"Attendance",
		filters=[
			["employee", "in", employees],
			["attendance_date", "between", [from_date, to_date]],
			["docstatus", "=", 1],
		],
		fields=["name", "employee", "attendance_date"],
	)

	submitted_attendance = {}
	for record in attendance_records:
		key = (record.employee, record.attendance_date)
		if key in checkin_days:
			submitted_attendance[key] = record.name

	return submitted_attendance


def get_employee_checkins(from_date, to_date):
	EmployeeCheckin = frappe.qb.DocType("Employee Checkin")
	Attendance = frappe.qb.DocType("Attendance")

	return (
		frappe.qb.from_(EmployeeCheckin)
		.left_join(Attendance)
		.on(Attendance.name == EmployeeCheckin.attendance)
		.select(
			EmployeeCheckin.name,
			EmployeeCheckin.employee,
			EmployeeCheckin.log_type,
			EmployeeCheckin.time,
			EmployeeCheckin.shift,
			EmployeeCheckin.skip_auto_attendance,
			EmployeeCheckin.attendance,
			Attendance.docstatus.as_("attendance_docstatus"),
		)
		.where(Date(EmployeeCheckin.time).between(from_date, to_date))
		.where(EmployeeCheckin.skip_auto_attendance == 1)
		.orderby(EmployeeCheckin.employee)
		.orderby(EmployeeCheckin.time)
	).run(as_dict=True)


def get_marked_attendance_dates_between(employee, date):
	return frappe.db.get_value(
		"Attendance",
		{"employee": employee, "attendance_date": date, "docstatus": ("<", 2)},
		["name", "docstatus"],
		as_dict=True,
	)
