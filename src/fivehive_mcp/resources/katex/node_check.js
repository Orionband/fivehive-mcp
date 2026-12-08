// Node entry point: JSON {macros, items} on stdin, JSON [{index, message}] on stdout.
const fs = require("fs");
const path = require("path");
const vm = require("vm");

for (const file of ["katex.min.js", "mhchem.min.js", "check.js"]) {
  vm.runInThisContext(fs.readFileSync(path.join(__dirname, file), "utf8"), { filename: file });
}

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => (input += chunk));
process.stdin.on("end", () => {
  process.stdout.write(JSON.stringify(fivehiveCheck(JSON.parse(input))));
});
