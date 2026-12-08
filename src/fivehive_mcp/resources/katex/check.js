// Renders each formula with the website's KaTeX settings and returns the failures.
// Loaded after katex.min.js and mhchem.min.js, in Node or in a browser page.
function fivehiveCheck(input) {
  const errors = [];
  input.items.forEach(function (item, index) {
    try {
      katex.renderToString(item.tex, {
        throwOnError: true,
        displayMode: Boolean(item.display),
        output: "html",
        macros: Object.assign({}, input.macros),
      });
    } catch (error) {
      errors.push({ index: index, message: String((error && error.message) || error) });
    }
  });
  return errors;
}
