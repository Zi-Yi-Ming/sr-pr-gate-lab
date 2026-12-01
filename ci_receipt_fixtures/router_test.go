package routerlab

import "testing"

func route(model string) string {
	if model == "" {
		return "fallback"
	}
	return model
}

func TestMaintainedRouterDefaults(t *testing.T) {
	for _, test := range []struct{ model, want string }{
		{"", "fallback"},
		{"local-model", "local-model"},
	} {
		if got := route(test.model); got != test.want {
			t.Errorf("route(%q) = %q, want %q", test.model, got, test.want)
		}
	}
}
