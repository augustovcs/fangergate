package store

import "testing"

func TestLookup(t *testing.T) {
	v, ok := Lookup(map[string]string{"a": "1"}, "a")
	if !ok || v != "1" {
		t.Fatalf("got %q %v", v, ok)
	}
}
