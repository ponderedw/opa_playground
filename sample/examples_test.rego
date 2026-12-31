# Runs every input of examples.json and checks the answer next to it.
#
#   opa test sample/policies sample/data sample/examples_test.rego examples:sample/examples.json
package examples_test

wrong contains example.name if {
	some example in data.examples
	answer := data.maple.decision with input as example.input
	answer != example.expect
}

wrong contains example.name if {
	some example in data.examples
	not data.maple.decision with input as example.input
}

test_every_example_gives_the_expected_answer if {
	count(data.examples) > 0
	count(wrong) == 0
}

# The rules live here, the people come from SSO.
test_no_person_in_the_data if {
	people := {example.input.user.id | some example in data.examples}
	values := {value | walk([data.district, data.gradebook, data.lessons], [_, value]); is_string(value)}
	keys := {key | walk([data.district, data.gradebook, data.lessons], [path, _]); some key in path}
	count(people & (values | keys)) == 0
}
