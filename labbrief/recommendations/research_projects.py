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
        rows = c.execute("SELECT * FROM research_projects ORDER BY id").fetchall()
        self.weights = {r["id"]: r["weight"] for r in rows if r["weight"] != 1}
        self.projects = [dict(id=r["id"], name=r["name"], terms=json.loads(r["terms"])) for r in rows]
        self.manual = dict(c.execute("SELECT doc,coalesce(project,0) FROM paper_projects"))
        self.by_doc = {}
        self.related = {}
        self.focused = set()
        self.weak_prior = set()
        self.groups = {0: {}}
        terms = {}
        anchors = {}
        for p in self.projects:
            self.groups[p["id"]] = {}
            support = set(semantic.support_terms(p["terms"]))
            anchors[p["id"]] = {semantic.term_key(w) for w in p["terms"] if w not in support}
            for word in p["terms"]:
                terms.setdefault(semantic.term_key(word), set()).add(p["id"])
        multiple = sum(bool(group) for group in anchors.values()) > 1
        for doc, paper in items.items():
            if not s.reading_paper(paper):
                continue
            project = self.manual.get(doc, 0)
            if doc not in self.manual and terms:
                project, related, hits = self._classify(paper, terms)
                # A shared collection can span unrelated projects. A lone hit
                # on a multi-term project supplies little project evidence.
                if multiple and len(hits) < 2 and (not project or len(anchors[project]) > 1):
                    self.weak_prior.add(doc)
                if related:
                    self.related[doc] = related
                # A project with both "SiC" and "interface conductance" must not
                # turn a lone material hit back into an on-topic recommendation.
                if project and hits & anchors[project]:
                    self.focused.add(doc)
            elif project:
                self.focused.add(doc)
            self.by_doc[doc] = project
            self.groups[project][doc] = paper
        for p in self.projects:
            p["count"] = len(self.groups[p["id"]])

    @staticmethod
    def _classify(paper, terms):
        hits, strong = semantic.project_evidence(paper, terms)
        counts = {}
        for word in hits:
            for project in terms[word]:
                counts[project] = counts.get(project, 0) + 1
        best = max(counts.values(), default=0)
        leaders = [key for key, count in counts.items() if count == best]
        primary = leaders[0] if len(leaders) == 1 else 0
        # Each direction needs independent evidence. A shared keyword in several
        # projects cannot create multiple votes, nor can an inferred link break ties.
        distinct = {pid for word in strong if len(terms[word]) == 1 for pid in terms[word]}
        if len(distinct) < 2 or (primary and primary not in distinct):
            return primary, [], hits
        return primary, sorted(distinct - {primary}), hits

    def subset(self, project):
        if project not in self.groups:
            raise ValueError("项目已不存在，请刷新。")
        return self.groups[project]
