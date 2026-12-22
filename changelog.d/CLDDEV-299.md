#### Fixed - crew: an arithmetic shift no longer hides the lines after it from the guards (CLDDEV-299)

- **Summary.** The cloud, environment and Terraform guards and the commit trailer check now judge the lines after a bash arithmetic shift such as `((x=1<<2))`.
- They took its `<<` for the start of a here-document and read the next lines as data, so a force push, a destructive SQL statement, a `terraform destroy` or an environment dump there passed. The same held for `for ((...))`, `$[...]`, array subscripts and a `((` split over two lines.
- The cloud guard also judges the text of a here-document that has no end line instead of dropping it.
- Each guard still judges the command as written, so nothing that was refused before is now allowed.
