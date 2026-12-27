//! `tool_name` of a hook payload, read the way `crew_hook.parse_payload` reads it: one optional BOM, strict
//! UTF-8, Python's `json` grammar (NaN and Infinity, lone surrogates, control characters refused, integers of
//! at most 4300 digits), the last duplicate key winning. Anything else is "cannot tell" (None).

const MAX_INT_DIGITS: usize = 4300;

enum Open {
    Object,
    Array,
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl Reader<'_> {
    fn space(&mut self) {
        while matches!(self.bytes.get(self.at), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.at += 1;
        }
    }

    fn eat(&mut self, byte: u8) -> bool {
        let found = self.bytes.get(self.at) == Some(&byte);
        self.at += usize::from(found);
        found
    }

    fn word(&mut self, word: &str) -> bool {
        let found = self.bytes[self.at..].starts_with(word.as_bytes());
        if found {
            self.at += word.len();
        }
        found
    }

    fn digits(&mut self) -> usize {
        let start = self.at;
        while self.bytes.get(self.at).is_some_and(u8::is_ascii_digit) {
            self.at += 1;
        }
        self.at - start
    }

    fn number(&mut self) -> Option<()> {
        self.eat(b'-');
        let whole = if self.eat(b'0') { 1 } else { self.digits() };
        if whole == 0 {
            return None;
        }
        let mut integer = true;
        let mark = self.at;
        if self.eat(b'.') {
            if self.digits() == 0 {
                self.at = mark;
            } else {
                integer = false;
            }
        }
        let mark = self.at;
        if self.eat(b'e') || self.eat(b'E') {
            let _ = self.eat(b'+') || self.eat(b'-');
            if self.digits() == 0 {
                self.at = mark;
            } else {
                integer = false;
            }
        }
        (!integer || whole <= MAX_INT_DIGITS).then_some(())
    }

    fn hex4(&mut self) -> Option<u32> {
        let text = self.bytes.get(self.at..self.at + 4)?;
        if !text.iter().all(u8::is_ascii_hexdigit) {
            return None;
        }
        self.at += 4;
        u32::from_str_radix(std::str::from_utf8(text).ok()?, 16).ok()
    }

    /// A string, after its opening quote. A lone surrogate becomes U+FFFD: it equals no name in the table.
    fn string(&mut self) -> Option<String> {
        let mut out = Vec::new();
        loop {
            let byte = *self.bytes.get(self.at)?;
            self.at += 1;
            match byte {
                b'"' => return String::from_utf8(out).ok(),
                0..0x20 => return None,
                b'\\' => {
                    let escape = *self.bytes.get(self.at)?;
                    self.at += 1;
                    let ch = match escape {
                        b'"' => '"',
                        b'\\' => '\\',
                        b'/' => '/',
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => {
                            let mut code = self.hex4()?;
                            if (0xD800..0xDC00).contains(&code) && self.bytes[self.at..].starts_with(b"\\u") {
                                let mark = self.at;
                                self.at += 2;
                                let low = self.hex4()?;
                                if (0xDC00..0xE000).contains(&low) {
                                    code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
                                } else {
                                    self.at = mark;
                                }
                            }
                            char::from_u32(code).unwrap_or('\u{fffd}')
                        }
                        _ => return None,
                    };
                    out.extend_from_slice(ch.encode_utf8(&mut [0; 4]).as_bytes());
                }
                _ => out.push(byte),
            }
        }
    }

    /// A key and its colon, inside an object.
    fn key(&mut self) -> Option<String> {
        self.space();
        if !self.eat(b'"') {
            return None;
        }
        let key = self.string()?;
        self.space();
        self.eat(b':').then_some(key)
    }
}

/// The payload's `tool_name`, when the payload is one JSON object and the name is a string. The walk keeps its
/// own stack, so nesting depth costs no program stack.
pub fn tool_name(raw: &[u8]) -> Option<String> {
    let text = std::str::from_utf8(raw.strip_prefix(b"\xef\xbb\xbf").unwrap_or(raw)).ok()?;
    let mut reader = Reader { bytes: text.as_bytes(), at: 0 };
    let mut open: Vec<Open> = Vec::new();
    let mut tool: Option<String> = None;
    // True while the value about to be read is the top object's `tool_name`.
    let mut wanted = false;

    reader.space();
    if reader.bytes.get(reader.at) != Some(&b'{') {
        return None;
    }
    loop {
        reader.space();
        let mine = std::mem::take(&mut wanted);
        if mine {
            tool = None;
        }
        let next = *reader.bytes.get(reader.at)?;
        match next {
            b'{' | b'[' => {
                reader.at += 1;
                reader.space();
                let object = next == b'{';
                if !reader.eat(if object { b'}' } else { b']' }) {
                    open.push(if object { Open::Object } else { Open::Array });
                    if object {
                        let key = reader.key()?;
                        wanted = open.len() == 1 && key == "tool_name";
                    }
                    continue;
                }
            }
            b'"' => {
                reader.at += 1;
                let value = reader.string()?;
                if mine {
                    tool = Some(value);
                }
            }
            b'-' if reader.word("-Infinity") => {}
            b'-' | b'0'..=b'9' => reader.number()?,
            _ => {
                if !["true", "false", "null", "NaN", "Infinity"].iter().any(|word| reader.word(word)) {
                    return None;
                }
            }
        }
        // A value has ended: close containers until one has another member.
        loop {
            reader.space();
            let Some(container) = open.last() else {
                return (reader.at == reader.bytes.len()).then_some(tool).flatten();
            };
            let object = matches!(container, Open::Object);
            if reader.eat(b',') {
                if object {
                    let key = reader.key()?;
                    wanted = open.len() == 1 && key == "tool_name";
                }
                break;
            }
            if !reader.eat(if object { b'}' } else { b']' }) {
                return None;
            }
            open.pop();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::tool_name;

    fn name(raw: &str) -> Option<String> {
        tool_name(raw.as_bytes())
    }

    #[test]
    fn reads_the_top_level_name_only() {
        assert_eq!(name(r#"{"tool_name":"Bash"}"#).as_deref(), Some("Bash"));
        assert_eq!(name(r#"{"a":[{"tool_name":"x"}],"tool_name":"Edit","b":{}}"#).as_deref(), Some("Edit"));
        assert_eq!(name(r#"{"a":{"tool_name":"x"}}"#), None);
    }

    #[test]
    fn cannot_tell_is_none() {
        for raw in ["", "[]", "null", "{", r#"{"tool_name":"Bash"} x"#, r#"{"tool_name":"Bash",}"#] {
            assert_eq!(name(raw), None, "{raw}");
        }
    }

    #[test]
    fn deep_nesting_does_not_overflow() {
        let raw = format!(r#"{{"x":{}{},"tool_name":"Bash"}}"#, "[".repeat(200_000), "]".repeat(200_000));
        assert_eq!(name(&raw).as_deref(), Some("Bash"));
    }
}
