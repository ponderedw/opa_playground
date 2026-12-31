# Which classes a person sees grades for.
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

decision := {
	"scope": rule.scope,
	"classes": sort(classes),
	"hide": object.get(rule, "hide", []),
}

summary := sprintf("%s: sees %s", [rule.title, scope.text])
