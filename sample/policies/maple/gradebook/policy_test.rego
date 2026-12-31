package maple.gradebook_test

import data.maple.gradebook

today := "2026-01-15"

ask(user) := {"allow": allow, "classes": classes, "reasons": reasons} if {
	request := {"user": object.union({"contract_end": "2027-06-30"}, user), "resource": {"app": "gradebook"}, "today": today}
	allow := gradebook.allow with input as request
	classes := gradebook.classes with input as request
	reasons := gradebook.reasons with input as request
}

test_teacher_sees_own_classes if {
	answer := ask({"job": "teacher", "classes": ["math-7a", "math-7b"]})
	answer.allow
	answer.classes == {"math-7a", "math-7b"}
}

test_teacher_does_not_see_a_class_that_does_not_exist if {
	ask({"job": "teacher", "classes": ["math-7a", "no-such-class"]}).classes == {"math-7a"}
}

test_teacher_without_classes_is_refused if {
	answer := ask({"job": "teacher", "classes": []})
	not answer.allow
	answer.reasons == {"no class matches this person"}
}

test_counselor_sees_one_grade_level_at_their_school if {
	ask({"job": "counselor", "school": "lakeview", "grade_level": 7}).classes == {"math-7c", "art-7c"}
}

test_counselor_without_a_school_is_refused if {
	not ask({"job": "counselor", "grade_level": 7}).allow
}

test_principal_sees_every_class_at_their_school if {
	ask({"job": "principal", "school": "riverside"}).classes == {"algebra-9a", "chemistry-9a", "geometry-10a", "history-10a"}
}

test_analyst_sees_all_classes_without_names if {
	request := {"user": {"job": "district_analyst", "contract_end": "2027-06-30"}, "today": today}
	decision := gradebook.decision with input as request
	count(decision.classes) == count(data.district.classes)
	decision.hide == ["student_name"]
}

test_jobs_without_access if {
	every job in ["librarian", "substitute_teacher"] {
		answer := ask({"job": job, "school": "riverside", "classes": ["math-7a"]})
		not answer.allow
		answer.reasons == {sprintf("the job %s has no access to grades", [job])}
	}
}

test_contract_counts_until_its_last_day if {
	ask({"job": "principal", "school": "riverside", "contract_end": today}).allow
	answer := ask({"job": "principal", "school": "riverside", "contract_end": "2026-01-14"})
	not answer.allow
	answer.reasons == {"the contract ended on 2026-01-14"}
}

test_missing_dates_are_refused if {
	not gradebook.allow with input as {"user": {"job": "district_analyst"}, "today": today}
	not gradebook.allow with input as {"user": {"job": "district_analyst", "contract_end": "2027-06-30"}}
}

test_unknown_job_is_refused if {
	ask({"job": "volunteer"}).reasons == {"unknown job volunteer"}
	not gradebook.allow with input as {}
}
