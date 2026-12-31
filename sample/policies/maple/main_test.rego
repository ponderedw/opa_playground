package maple_test

teacher := {"id": "me", "job": "teacher", "classes": ["math-7a"], "contract_end": "2027-06-30"}

test_allowed_answer_has_no_reasons if {
	request := {"user": teacher, "resource": {"app": "gradebook"}, "today": "2026-01-15"}
	data.maple.allow with input as request
	data.maple.reasons == set() with input as request
}

test_unknown_or_missing_app_is_refused if {
	every resource in [{"app": "cafeteria"}, {}] {
		request := {"user": teacher, "resource": resource, "today": "2026-01-15"}
		not data.maple.allow with input as request
		data.maple.decision == {"comment": "Refused: unknown app", "result": null} with input as request
	}
}
