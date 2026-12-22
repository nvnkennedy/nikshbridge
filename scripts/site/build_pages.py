"""Build the pages of the website in docs/ that are not written by hand.

    python scripts/site/build_pages.py

docs/index.html is written by hand and holds the top bar, the footer and the
small script in <head> that picks the theme. This copies those three parts into
features, install, guide, releases and cli, whose sources are the *.src.html
files beside this script (with the marks @@HEAD@@, @@NAV@@ and @@FOOT@@). So a
change to the top bar or the footer is made once, in docs/index.html.

docs/cli.html also gets its commands here: they are read from the two
references, docs/COMMANDS_ADB.md and docs/COMMANDS_SSH.md, which a test compares
with the real parser. A command's row holds the first paragraph of its section
and the options of its table, in the references' own words.

Running it twice gives the same files. Nothing here runs when the site is
published: GitHub Pages serves docs/ as it is.

The other files of the site that are made, not written:
* docs/runs.js and docs/cli-help.js: scripts/site/record_runs.py
* docs/releases.json, the copy the pages fall back to when GitHub does not
  answer: gh api "repos/nvnkennedy/nikshbridge/releases?per_page=100", cut to
  tag_name, published_at, html_url, body, draft, prerelease and, of each asset,
  name, size and browser_download_url.
"""
import html
import io
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "docs")
BLOB = "https://github.com/nvnkennedy/nikshbridge/blob/main/docs/"
MOST_OPTIONS = 10       # of a command's options in its row; the reference has the rest


def read(path):
    with io.open(path, encoding="utf-8") as fh:
        return fh.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def piece(home, pattern, what):
    """The piece of docs/index.html that *pattern* finds, or stop and say which one is missing."""
    found = re.search(pattern, home, re.S)
    if not found:
        raise SystemExit("docs/index.html: no %s to copy" % what)
    return found.group(0)


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


# ---- the references: Markdown to the page's HTML ----

class Reference:
    """One of the two references: its sections, and how its links read on the page."""

    def __init__(self, name, kind, anchors):
        self.name, self.kind, self.anchors = name, kind, anchors
        self.intro, self.parts = [], []                # parts: [level, title, lines]
        fenced = False
        for line in read(os.path.join(DOCS, name)).replace("\r\n", "\n").split("\n"):
            if line.startswith("```"):
                fenced = not fenced
            head = None if fenced else re.match(r"(#{2,3}) (.+)$", line)
            if head:
                self.parts.append([len(head.group(1)), head.group(2).strip(), []])
            elif self.parts:
                self.parts[-1][2].append(line)
            else:
                self.intro.append(line)

    def body(self, title):
        return next(lines for _level, name, lines in self.parts if name == title)

    def under(self, title):
        """The third-level sections under the second-level one called *title*."""
        found, inside = [], False
        for level, name, lines in self.parts:
            if level == 2:
                inside = name == title
            elif inside:
                found.append((name, lines))
        return found

    def link(self, target):
        if re.match(r"https?://", target):
            return target
        if target.startswith("#"):
            own = re.match(r"#nikshbridge-(adb|ssh)-([a-z-]+)$", target)
            if own:
                return "#%s-%s" % own.groups()
            return self.anchors.get(target, BLOB + self.name + target)
        if target.startswith("../"):             # (a file of the repository, above docs/)
            return BLOB[:-len("docs/")] + target[3:]
        return BLOB + target

    def inline(self, text):
        """A line of Markdown as HTML: links, `code`, **bold**, *words*."""
        links = []

        def keep(found):
            links.append(found.groups())
            return "\x00%d\x00" % (len(links) - 1)

        text = re.sub(r"\[((?:`[^`]*`|[^\]`])+)\]\(([^)\s]+)\)", keep, text)
        out = []
        for i, bit in enumerate(text.split("`")):
            if i % 2:
                out.append("<code>%s</code>" % html.escape(bit, quote=False))
            else:
                bit = html.escape(bit, quote=False)
                bit = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", bit)
                out.append(re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])", r"<em>\1</em>", bit))
        text = "".join(out)
        return re.sub(r"\x00(\d+)\x00", lambda m: '<a href="%s">%s</a>' % (
            html.escape(self.link(links[int(m.group(1))][1])), self.inline(links[int(m.group(1))][0])), text)

    @staticmethod
    def cells(line):
        return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]

    def blocks(self, lines):
        """Lines of Markdown as the page's HTML: paragraphs, code, tables, lists, quotes, small headings."""
        out, i, n = [], 0, len(lines)
        while i < n:
            line = lines[i]
            if not line.strip() or line.strip() == "---":
                i += 1
            elif line.startswith("```"):
                j = i + 1
                while j < n and not lines[j].startswith("```"):
                    j += 1
                out.append('<div class="code"><pre><code>%s</code></pre></div>' % html.escape("\n".join(lines[i + 1:j]), quote=False))
                i = j + 1
            elif line.startswith("|"):
                j = i
                while j < n and lines[j].startswith("|"):
                    j += 1
                rows = [self.cells(row) for row in lines[i:j]]
                head = "".join("<th>%s</th>" % self.inline(c) for c in rows[0])
                body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % self.inline(c) for c in row) for row in rows[2:])
                out.append('<div class="table-wrap"><table class="cmds"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body))
                i = j
            elif line.startswith("#"):
                out.append("<h4>%s</h4>" % self.inline(line.lstrip("#").strip()))
                i += 1
            elif line.startswith(">"):
                j = i
                while j < n and lines[j].startswith(">"):
                    j += 1
                out.append("<blockquote><p>%s</p></blockquote>" % self.inline(" ".join(row.lstrip("> ").strip() for row in lines[i:j])))
                i = j
            elif re.match(r"(-|\d+\.) ", line):
                tag, items = ("ul" if line.startswith("-") else "ol"), []
                while i < n and (re.match(r"(-|\d+\.) ", lines[i]) or (lines[i].startswith("  ") and lines[i].strip())):
                    if re.match(r"(-|\d+\.) ", lines[i]):
                        items.append(re.sub(r"^(-|\d+\.) ", "", lines[i]).strip())
                    else:
                        items[-1] += " " + lines[i].strip()
                    i += 1
                out.append("<%s>%s</%s>" % (tag, "".join("<li>%s</li>" % self.inline(item) for item in items), tag))
            else:
                j = i
                while j < n and lines[j].strip() and not re.match(r"(```|\||#|>|(-|\d+\.) )", lines[j]):
                    j += 1
                out.append("<p>%s</p>" % self.inline(" ".join(row.strip() for row in lines[i:j])))
                i = j
        return "\n".join(out)

    def command(self, title, lines):
        """A command's row: its name, the first paragraph of its section, the options of its table."""
        word = re.match(r"`nikshbridge %s ([a-z-]+)`$" % self.kind, title).group(1)
        i = 0
        while i < len(lines) and not lines[i].strip():
            i += 1
        j = i
        while j < len(lines) and lines[j].strip() and not re.match(r"(```|\|)", lines[j]):
            j += 1
        says = self.inline(" ".join(row.strip() for row in lines[i:j]))
        first = []                               # (only the first table of a section lists its options)
        for row in lines:
            if row.startswith("|"):
                first.append(self.cells(row))
            elif first:
                break
        options = [row[0] for row in first[2:]] if first and first[0][0] in ("Option", "Subcommand") else []
        shown = " ".join(self.inline(option) for option in options[:MOST_OPTIONS])
        if len(options) > MOST_OPTIONS:
            shown += " and %d more." % (len(options) - MOST_OPTIONS)
        if any("(#connection-options)" in row for row in lines):
            shown += (" " if shown else "") + '<a href="#ssh-options">connection options</a>'
        where = "%s%s#nikshbridge-%s-%s" % (BLOB, self.name, self.kind, word)
        shown += (" " if shown else "") + '<a class="ref" href="%s">Reference</a>' % where
        return ('            <tr data-cmd="{k} {w}" id="{k}-{w}"><td><code>{k} {w}</code></td><td>{says}</td><td>{shown}</td></tr>'
                .format(k=self.kind, w=word, says=says, shown=shown)), word

    def group(self, title):
        """A second-level section whose third-level ones are commands, as a table of them."""
        rows, words = [], []
        for name, lines in self.under(title):
            row, word = self.command(name, lines)
            rows.append(row)
            words.append(word)
        own = "%s-%s" % (self.kind, slug(title))
        intro = self.blocks(self.body(title))
        return own, title, words, """
      <article class="feature cli-group" id="{own}" data-fam="{kind}">
        <h3>{title}</h3>
{intro}
        <div class="table-wrap"><table class="cmds">
          <thead><tr><th>Command</th><th>What it does</th><th>Options</th></tr></thead>
          <tbody>
{rows}
          </tbody>
        </table></div>
      </article>""".format(own=own, kind=self.kind, title=html.escape(title, quote=False), intro=intro, rows="\n".join(rows))


def article(own, title, body):
    return """
      <article class="feature doc-md" id="%s">
        <h3>%s</h3>
%s
      </article>""" % (own, html.escape(title, quote=False), body)


def cli_page():
    """The marks of cli.src.html and what goes in their place."""
    anchors = {"#global-options": "#adb-options", "#connection-options": "#ssh-options", "#output-and-exit-codes": "#output",
               "#environment-variables": "#env", "#getting-started": "#start", "#conventions": "#output"}
    adb = Reference("COMMANDS_ADB.md", "adb", anchors)
    ssh = Reference("COMMANDS_SSH.md", "ssh", anchors)
    groups = {}
    for ref in (adb, ssh):
        groups[ref.kind] = [title for level, title, _lines in ref.parts if level == 2 and any(
            name.startswith("`nikshbridge %s " % ref.kind) for name, _l in ref.under(title))]
        for title in groups[ref.kind]:
            anchors["#" + slug(title)] = "#%s-%s" % (ref.kind, slug(title))

    usage = [line for line in ssh.intro if line.strip()]
    fence = [i for i, line in enumerate(usage) if line.startswith("```")]
    parts = [article("start", "Getting started", adb.blocks(adb.body("Getting started")) + "\n" + ssh.blocks(usage[fence[0]:fence[1] + 1])),
             article("adb-options", "nikshbridge adb: global options", adb.blocks(adb.body("Global options"))),
             article("ssh-options", "nikshbridge ssh: connection options", ssh.blocks(ssh.body("Connection options"))),
             article("credentials", "nikshbridge ssh: credentials and saved sessions", "\n".join(
                 "<h4>%s</h4>\n%s" % (name, ssh.blocks(lines)) for name, lines in ssh.under("Conventions")
                 if name in ("Credentials", "Saved sessions", "State folder"))),
             article("output", "Output and exit codes", "<h4>nikshbridge adb</h4>\n" + adb.blocks(adb.body("Output and exit codes")) + "\n" + "\n".join(
                 "<h4>nikshbridge ssh: %s</h4>\n%s" % (name, ssh.blocks(lines)) for name, lines in ssh.under("Conventions")
                 if name in ("JSON output", "Exit codes", "Output encoding"))),
             article("env", "Environment variables", adb.blocks(adb.body("Environment variables")))]
    toc = [("start", "Getting started"), ("adb-options", "adb options"), ("ssh-options", "ssh options"), ("credentials", "Credentials"),
           ("output", "Output"), ("env", "Environment")]
    count, ids = {}, set()
    for ref, name, says in ((adb, "nikshbridge adb", "phones and head units"), (ssh, "nikshbridge ssh", "SSH, files, serial")):
        parts.append('\n      <h2 class="cli-fam" id="%s" data-fam="%s">%s <small>%s</small></h2>' % (ref.kind, ref.kind, name, says))
        count[ref.kind] = 0
        for title in groups[ref.kind]:
            own, shown, words, text = ref.group(title)
            parts.append(text)
            toc.append((own, "%s: %s" % (ref.kind, shown)))
            count[ref.kind] += len(words)
            for one in [own] + ["%s-%s" % (ref.kind, word) for word in words]:
                if one in ids:
                    raise SystemExit("docs/cli.html: two parts would be called %s" % one)
                ids.add(one)
    parts.append(article("more", "Other console scripts", adb.blocks(adb.body("Other console scripts")) + "\n<h4>Shell tab completion</h4>\n" +
                         adb.blocks(adb.body("Shell tab completion"))))
    toc.append(("more", "Other scripts"))
    links = "".join('<a href="#%s">%s</a>' % (own, html.escape(shown, quote=False)) for own, shown in toc)
    return {"@@TOC@@": "        " + links, "@@BODY@@": "".join(parts).lstrip("\n"),
            "@@N_ADB@@": str(count["adb"]), "@@N_SSH@@": str(count["ssh"]), "@@N_ALL@@": str(count["adb"] + count["ssh"])}


def main():
    home = read(os.path.join(DOCS, "index.html"))
    head = piece(home, r"<script>\s*\(function \(\) \{\s*var d = document\.documentElement.*?</script>",
                 "theme script in <head>")
    head += '\n<link rel="stylesheet" href="site.css">'
    nav = piece(home, r'<header class="nav">.*?</header>', "top bar")
    foot = piece(home, r'<footer class="foot">.*?</footer>', "footer")

    for name in ("features", "install", "guide", "releases", "cli"):
        page = read(os.path.join(HERE, name + ".src.html"))
        marks = [("@@HEAD@@", head), ("@@NAV@@", nav), ("@@FOOT@@", foot)]
        if name == "cli":
            marks += sorted(cli_page().items())
        for mark, part in marks:
            if page.count(mark) != 1:
                raise SystemExit("%s.src.html: the mark %s must be there once" % (name, mark))
            page = page.replace(mark, part)
        left = re.search(r"@@[A-Z_]+@@", page)
        if left:
            raise SystemExit("%s.src.html: nothing is known for the mark %s" % (name, left.group(0)))
        write(os.path.join(DOCS, name + ".html"), page)
        print("docs/%s.html" % name)


if __name__ == "__main__":
    main()
