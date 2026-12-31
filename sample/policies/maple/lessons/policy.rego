# What a person can do with a lesson plan.
#
# Contracts are not checked here: lesson plans say nothing about students.
package maple.lessons

job := object.get(input, ["user", "job"], "(none)")

# The rule for this job: see lessons/data.json.
rule := data.lessons.jobs[job]

draft if input.resource.status == "draft"

# A draft is visible to its author and to jobs that see every draft.
sees_draft if input.resource.author == input.user.id

sees_draft if rule.sees_drafts

# Every reason to refuse.
reasons contains sprintf("unknown job %v", [job]) if not rule

reasons contains "this lesson plan is a draft by someone else" if {
	draft
	not sees_draft
}

default allow := false

allow if count(reasons) == 0

decision := {"actions": rule.actions}

summary := sprintf("%s: can %s", [rule.title, concat(", ", rule.actions)])
