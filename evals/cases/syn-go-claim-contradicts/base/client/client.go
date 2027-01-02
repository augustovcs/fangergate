package client

import (
	"net/http"
	"time"
)

// New returns the HTTP client used for all upstream calls.
func New() *http.Client {
	return &http.Client{
		Timeout: 10 * time.Second,
	}
}
