# Version 2: substitute teachers see the classes they cover.
# SSO sends those in a new field, input.user.covering.
#
# To try it: Compare page, version B, "Load file". It holds one mistake.
package maple.gradebook

job := object.get(input, ["user", "job"], "(none)")

# The rule for this job, and what its scope means: see gradebook/data.json.
rule := data.gradebook.jobs[job]

scope := data.gradebook.scopes[rule.scope]

# Classes listed in the input, such as the ones a teacher teaches.
classes contains id if {
	some id in input.user[scope.listed_in]
	data.district.classes[id]
}

# Classes that match the person, such as those of the same school.
classes contains id if {
	some id, class in data.district.classes
	every field in scope.same_as_user {
		class[field] == input.user[field]
	}
}

# New: classes the person covers for someone else.
covered contains id if {
	some id in input.user.covering
	data.district.classes[id]
}

gives_classes if scope.listed_in

gives_classes if scope.same_as_user

# Dates like 2026-01-15 sort correctly as text. When one is missing, neither rule holds.
contract_valid if input.user.contract_end >= input.today

contract_over if input.user.contract_end < input.today

# Every reason to refuse.
reasons contains sprintf("unknown job %v", [job]) if not rule

reasons contains sprintf("the contract ended on %v", [input.user.contract_end]) if contract_over

reasons contains "the contract end date or today's date is missing" if {
	not contract_valid
	not contract_over
}

reasons contains sprintf("the job %v has no access to grades", [job]) if {
	rule
	not gives_classes
}

reasons contains "no class matches this person" if {
	gives_classes
	count(classes) == 0
}

default allow := false

allow if count(reasons) == 0

# New: covering a class is enough to see its grades.
allow if count(covered) > 0

decision := {
	"scope": "covered_classes",
	"classes": sort(covered),
	"hide": [],
} if {
	count(covered) > 0
} else := {
	"scope": rule.scope,
	"classes": sort(classes),
	"hide": object.get(rule, "hide", []),
}

summary := sprintf("%s: sees the classes they cover", [rule.title]) if {
	count(covered) > 0
} else := sprintf("%s: sees %s", [rule.title, scope.text])
