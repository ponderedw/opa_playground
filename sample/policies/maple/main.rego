# The one address the Maple Valley apps ask: POST /v1/data/maple/decision
#
# The app sends who is asking (input.user, straight from SSO), what for
# (input.resource) and the date. The rules are in the data files.
package maple

# The policy that answers for each app.
apps := {
	"gradebook": data.maple.gradebook,
	"lessons": data.maple.lessons,
}

app := apps[input.resource.app]

default allow := false

allow if app.allow

# Why access was refused. Empty when it was not.
reasons := app.reasons if {
	app
	not allow
}

reasons := {"unknown app"} if not app

reasons := set() if allow

# What the app acts on: a comment for people and a result for the program.
decision := {"comment": app.summary, "result": app.decision} if allow

decision := {
	"comment": concat("", ["Refused: ", concat("; ", reasons)]),
	"result": null,
} if {
	not allow
}
