"""An alternating user/assistant tree with per-parent branch selection."""

import secrets
import time


def new_id():
    return secrets.token_hex(16)


def timestamp():
    return int(time.time() * 1000)


class Dialogue:
    def __init__(self, document=None):
        self.title_requested = document is not None
        if document is None:
            self.id = new_id()
            self.nodes = {}
            self.choices = {}
            self.title = ""
            self.model = ""
            self.created = self.updated = timestamp()
        else:
            self.id = document["id"]
            self.nodes = dict(document["nodes"])
            self.choices = dict(document["choices"])
            self.title, self.model = document["title"], document["model"]
            self.created, self.updated = document["created"], document["updated"]

    def path(self):
        parent = ""
        seen = set()
        while (child := self.choices.get(parent)) not in seen:
            node = self.nodes.get(child)
            if node is None or node["parent"] != parent:
                return
            yield node
            parent = node["id"]
            seen.add(parent)

    def prefix(self, parent):
        nodes = []
        while parent:
            node = self.nodes[parent]
            nodes.append(node)
            parent = node["parent"]
        return list(reversed(nodes))

    def append(self, parent, role, **fields):
        identifier = new_id()
        node = {"id": identifier, "parent": parent, "role": role, **fields}
        self.nodes[identifier] = node
        self.choices[parent] = identifier
        return node

    def answer(self, node, result):
        self.nodes[node["id"]] = {**node, "result": result}
        self.updated = timestamp()

    def branches(self, node):
        peers = [item["id"] for item in self.nodes.values() if item["parent"] == node["parent"]]
        return {"index": peers.index(node["id"]) + 1, "count": len(peers),
                "prev": peers[peers.index(node["id"]) - 1] if peers[0] != node["id"] else None,
                "next": peers[peers.index(node["id"]) + 1] if peers[-1] != node["id"] else None}

    def select(self, identifier):
        for item in self.prefix(identifier):
            self.choices[item["parent"]] = item["id"]

    def view(self):
        return [{**node, "branch": self.branches(node)} for node in self.path()]

    def snapshot(self):
        return {
            "id": self.id, "title": self.title, "model": self.model, "created": self.created, "updated": self.updated,
            "nodes": dict(self.nodes), "choices": dict(self.choices),
        }
