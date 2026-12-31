package maple.lessons_test

import data.maple.lessons

published := {"app": "lessons", "status": "published", "author": "someone"}

draft := {"app": "lessons", "status": "draft", "author": "someone"}

test_each_job_has_its_actions if {
	every job, rule in data.lessons.jobs {
		request := {"user": {"id": "me", "job": job}, "resource": published}
		lessons.allow with input as request
		lessons.decision == {"actions": rule.actions} with input as request
	}
}

test_counselor_can_only_view if {
	lessons.decision == {"actions": ["view"]} with input as {"user": {"id": "me", "job": "counselor"}, "resource": published}
}

test_author_sees_own_draft if {
	lessons.allow with input as {"user": {"id": "someone", "job": "teacher"}, "resource": draft}
}

test_principal_sees_every_draft if {
	lessons.allow with input as {"user": {"id": "me", "job": "principal"}, "resource": draft}
}

test_others_do_not_see_a_draft if {
	every job in ["teacher", "librarian", "counselor"] {
		request := {"user": {"id": "me", "job": job}, "resource": draft}
		not lessons.allow with input as request
		lessons.reasons == {"this lesson plan is a draft by someone else"} with input as request
	}
}

test_draft_without_an_author_or_id_is_refused if {
	not lessons.allow with input as {"user": {"job": "teacher"}, "resource": {"app": "lessons", "status": "draft"}}
}

test_unknown_job_is_refused if {
	request := {"user": {"id": "me", "job": "volunteer"}, "resource": published}
	not lessons.allow with input as request
	lessons.reasons == {"unknown job volunteer"} with input as request
}
