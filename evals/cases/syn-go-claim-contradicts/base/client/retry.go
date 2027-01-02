package client

import "net/http"

// Do sends the request, trying again after a server error.
func Do(c *http.Client, req *http.Request) (*http.Response, error) {
	res, err := c.Do(req)
	if err == nil && res.StatusCode >= 500 && req.Method == http.MethodGet {
		res.Body.Close()
		return c.Do(req)
	}
	return res, err
}
