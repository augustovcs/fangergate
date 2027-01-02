package store

import "testing"

func TestGet(t *testing.T) {
	v, ok := Get(map[string]string{"a": "1"}, "a")
	if !ok || v != "1" {
		t.Fatalf("got %q %v", v, ok)
	}
}
