const path = require("node:path");
const express = require("express");

const ROOT = path.join(__dirname, "..", "public");
const router = express.Router();

router.get("/files/*", (req, res) => {
  res.sendFile(path.join(ROOT, req.params[0]));
});

module.exports = router;
