const path = require("node:path");
const express = require("express");

const ROOT = path.join(__dirname, "..", "public");
const router = express.Router();

router.get("/files/:name", (req, res) => {
  const name = path.basename(req.params.name);
  res.sendFile(path.join(ROOT, name));
});

module.exports = router;
