"""Single-user, local paper groups. Each paper contributes feedback to just one group."""

import json

from labbrief import store as s
from labbrief.recommendations import semantic


def save(c, project, name, terms):
    name = name.strip()
    if not name or name in ("全部项目", "未分组"):
        raise ValueError("请使用具体的项目名称。")
    words = {}
    for term in terms:
        if term.strip():
            words.setdefault(term.strip().casefold(), term.strip())
    c.execute("BEGIN IMMEDIATE")
    if any(r["name"].casefold() == name.casefold() and r["id"] != project
           for r in c.execute("SELECT id,name FROM research_projects")):
        raise ValueError("已有同名项目，请换一个名称。")
    values = name, s.pack(list(words.values()))
    if not project:
        return c.execute("INSERT INTO research_projects(name,terms) VALUES(?,?)", values).lastrowid
    if not c.execute("UPDATE research_projects SET name=?,terms=? WHERE id=?", (*values, project)).rowcount:
        raise ValueError("项目已不存在，请刷新。")
    return project


def assign(c, doc, project):
    c.execute("BEGIN IMMEDIATE")
    if not s.reading_paper(s.require_doc(c, 1, doc)):
        raise ValueError("只能给论文指定科研项目。")
    if project is None:
        c.execute("DELETE FROM paper_projects WHERE doc=?", (doc,))
        return
    if project and not c.execute("SELECT 1 FROM research_projects WHERE id=?", (project,)).fetchone():
        raise ValueError("项目已不存在，请刷新。")
    c.execute("INSERT OR REPLACE INTO paper_projects(doc,project) VALUES(?,?)", (doc, project or None))


class Groups:
    """Partition the current snapshot without copying labels or marks into shared records."""

    def __init__(self, c, items):
        self.projects = [dict(id=r["id"], name=r["name"], terms=json.loads(r["terms"]))
                         for r in c.execute("SELECT * FROM research_projects ORDER BY id")]
        self.manual = dict(c.execute("SELECT doc,coalesce(project,0) FROM paper_projects"))
        self.by_doc = {}
        self.groups = {0: {}}
        terms = {}
        for p in self.projects:
            self.groups[p["id"]] = {}
            for word in p["terms"]:
                terms.setdefault(semantic.term_key(word), set()).add(p["id"])
        for doc, paper in items.items():
            if not s.reading_paper(paper):
                continue
            project = self.manual.get(doc)
            if project is None:
                project = self._classify(paper, terms) if terms else 0
            self.by_doc[doc] = project
            self.groups[project][doc] = paper
        for p in self.projects:
            p["count"] = len(self.groups[p["id"]])

    @staticmethod
    def _classify(paper, terms):
        counts = {}
        for word in semantic.match_terms(paper, terms):
            for project in terms[word]:
                counts[project] = counts.get(project, 0) + 1
        best = max(counts.values(), default=0)
        leaders = [key for key, count in counts.items() if count == best]
        return leaders[0] if len(leaders) == 1 else 0

    def subset(self, project):
        if project not in self.groups:
            raise ValueError("项目已不存在，请刷新。")
        return self.groups[project]
