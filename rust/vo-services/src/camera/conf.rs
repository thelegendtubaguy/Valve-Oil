//! The printer's camera in `crowsnest.conf`: the section streamed on port 8080, its size, frame rate, and the picture
//! controls crowsnest sets when it starts (`v4l2ctl: brightness=10,contrast=40`). Only the options changed are written,
//! and comments stay.

/// A line's option name and value, without its comment, as crowsnest reads them.
fn option(line: &str) -> Option<(&str, &str)> {
    let line = line.split('#').next().unwrap_or("");
    let (name, value) = line.split_once([':', '='])?;
    let name = name.trim();
    (!name.is_empty() && !name.starts_with('[')).then_some((name, value.trim()))
}

fn section(line: &str) -> Option<&str> {
    line.trim().strip_prefix('[')?.split(']').next().map(str::trim)
}

/// `crowsnest.conf` with the camera's section found.
pub struct Conf {
    lines: Vec<String>,
    from: usize,
    to: usize,
}

impl Conf {
    /// None without a camera on `port`.
    pub fn parse(text: &str, port: &str) -> Option<Conf> {
        let lines: Vec<String> = text.split_inclusive('\n').map(str::to_string).collect();
        let heads: Vec<usize> = (0..lines.len())
            .filter(|index| section(&lines[*index]).is_some())
            .collect();
        for (index, head) in heads.iter().enumerate() {
            let to = heads.get(index + 1).copied().unwrap_or(lines.len());
            let camera = section(&lines[*head]).is_some_and(|name| name.starts_with("cam "));
            if camera
                && lines[head + 1..to]
                    .iter()
                    .filter_map(|line| option(line))
                    .any(|found| found == ("port", port))
            {
                return Some(Conf {
                    from: head + 1,
                    to,
                    lines,
                });
            }
        }
        None
    }

    pub fn get(&self, name: &str) -> Option<&str> {
        self.lines[self.from..self.to]
            .iter()
            .filter_map(|line| option(line))
            .find(|(found, _)| *found == name)
            .map(|(_, value)| value)
    }

    /// Set the option where it is, keeping a comment beside it, or after the section's last option. None removes it.
    pub fn set(&mut self, name: &str, value: Option<&str>) {
        let at = (self.from..self.to).find(|index| option(&self.lines[*index]).is_some_and(|(found, _)| found == name));
        match (at, value) {
            (Some(at), Some(value)) => {
                let line = &self.lines[at];
                let comment = line
                    .find('#')
                    .map(|from| format!("  {}", line[from..].trim_end()))
                    .unwrap_or_default();
                let end = &line[line.trim_end_matches(['\r', '\n']).len()..];
                self.lines[at] = format!("{name}: {value}{comment}{end}");
            }
            (Some(at), None) => {
                self.lines.remove(at);
                self.to -= 1;
            }
            (None, Some(value)) => {
                let last = (self.from..self.to)
                    .rev()
                    .find(|index| option(&self.lines[*index]).is_some());
                let after = last.map_or(self.from, |last| last + 1);
                if let Some(line) = self.lines.get_mut(after - 1).filter(|line| !line.ends_with('\n')) {
                    line.push('\n');
                }
                self.lines.insert(after, format!("{name}: {value}\n"));
                self.to += 1;
            }
            (None, None) => {}
        }
    }

    pub fn text(&self) -> String {
        self.lines.concat()
    }

    /// The picture controls saved, in order.
    pub fn controls(&self) -> Vec<(String, String)> {
        self.get("v4l2ctl")
            .unwrap_or("")
            .split(',')
            .filter_map(|pair| pair.split_once('='))
            .map(|(name, value)| (name.trim().to_string(), value.trim().to_string()))
            .filter(|(name, _)| !name.is_empty())
            .collect()
    }

    pub fn set_controls(&mut self, controls: &[(String, String)]) {
        let text = controls
            .iter()
            .map(|(name, value)| format!("{name}={value}"))
            .collect::<Vec<_>>()
            .join(",");
        self.set("v4l2ctl", (!text.is_empty()).then_some(text.as_str()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TEXT: &str = "[crowsnest]\nlog_level: verbose # port: 8080\n\n[cam 2]\nport: 8081\nresolution: 1x1\n\n[cam 1]\nmode: ustreamer  # ustreamer\nport: 8080       # HTTP\ndevice:/dev/v4l/by-id/usb-a-index0\nresolution: 640x480                    # widthxheight format\nmax_fps: 15\ncustom_flags: --slowdown\n#v4l2ctl:            # Add parameters\n";

    #[test]
    fn it_reads_the_camera_on_the_port_and_changes_only_what_is_set() {
        let mut conf = Conf::parse(TEXT, "8080").unwrap();
        assert_eq!(conf.get("device"), Some("/dev/v4l/by-id/usb-a-index0"));
        assert_eq!(conf.get("resolution"), Some("640x480"));
        assert!(conf.controls().is_empty());
        conf.set("resolution", Some("1280x720"));
        conf.set_controls(&[("brightness".into(), "10".into()), ("contrast".into(), "-4".into())]);
        let text = conf.text();
        assert_eq!(
            text,
            TEXT.replace("resolution: 640x480                    #", "resolution: 1280x720  #")
                .replace(
                    "custom_flags: --slowdown\n",
                    "custom_flags: --slowdown\nv4l2ctl: brightness=10,contrast=-4\n"
                )
        );
        let mut again = Conf::parse(&text, "8080").unwrap();
        assert_eq!(again.controls()[1], ("contrast".into(), "-4".into()));
        again.set_controls(&[]);
        assert!(!again.text().contains("brightness"));
        assert!(Conf::parse(TEXT, "8082").is_none());
    }

    #[test]
    fn it_keeps_windows_line_ends_and_a_last_line_without_one() {
        let mut conf = Conf::parse("[cam 1]\r\nport: 8080\r\nmax_fps: 15", "8080").unwrap();
        conf.set("port", Some("8080"));
        conf.set("v4l2ctl", Some("gain=1"));
        assert_eq!(conf.text(), "[cam 1]\r\nport: 8080\r\nmax_fps: 15\nv4l2ctl: gain=1\n");
    }
}
