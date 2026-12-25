#### Fixed - crew: `test_the_shells_agree` no longer fails at random (CLDDEV-325)

- **Summary.** Test only: a background job in one generated case could write its marker into the next
  case. Each case's output now goes through a pipe that ends when its jobs do. No guard code changed.
