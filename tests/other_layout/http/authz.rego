# Written for OPA before 1.0, with the import that made the new syntax available there.
package httpapi.authz

import rego.v1

default allow := false

allow if {
	input.method == "GET"
	input.path == ["public"]
}

allow if input.token.role == "admin"
