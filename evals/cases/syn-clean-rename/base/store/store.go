package store

// Get returns the value of key and whether it is there.
func Get(m map[string]string, key string) (string, bool) {
	v, ok := m[key]
	return v, ok
}
