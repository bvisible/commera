//// Neoffice — added file (no upstream equivalent): the category tree as the Categories page draws it, read from
//// neoffice_theme.shop_categories.get_categories (depth first, the siblings in the shop's order). The rules of the
//// tree stay on the server: nothing here decides what may be shown or moved.

export function indexTree(nodes) {
  const byName = new Map(nodes.map((node) => [node.name, node]))
  const children = new Map(nodes.map((node) => [node.name, []]))
  const roots = []
  for (const node of nodes) {
    if (node.parent && byName.has(node.parent)) children.get(node.parent).push(node.name)
    else roots.push(node.name)
  }
  return { byName, children, roots }
}

// The place one step up (-1) or down (+1) among the siblings, as `shop_categories.move` takes it; null at an end.
export function moveTarget(tree, root, name, step) {
  const node = tree.byName.get(name)
  const siblings = node.parent ? tree.children.get(node.parent) : tree.roots
  const at = siblings.indexOf(name)
  const to = at + step
  if (at < 0 || to < 0 || to >= siblings.length) return null
  const before = step < 0 ? siblings[to] : (siblings[to + 1] ?? null)
  return { name, parent: node.parent ?? root, before }
}

// Where a category may be put: the first level, or any category but `name` and what it holds (none for a new one).
export function parentOptions(tree, root, name, firstLevel) {
  const options = [{ label: firstLevel, value: root }]
  const walk = (names, depth) => {
    for (const each of names) {
      if (each === name) continue
      options.push({ label: '– '.repeat(depth) + tree.byName.get(each).title, value: each })
      walk(tree.children.get(each), depth + 1)
    }
  }
  walk(tree.roots, 0)
  return options
}

// The names to draw under a search: each match and the way to it. Null when nothing is searched.
export function matching(tree, query) {
  const wanted = query.trim().toLocaleLowerCase()
  if (!wanted) return null
  const kept = new Set()
  for (const node of tree.byName.values()) {
    if (!node.title.toLocaleLowerCase().includes(wanted)) continue
    for (let each = node; each && !kept.has(each.name); each = tree.byName.get(each.parent)) kept.add(each.name)
  }
  return kept
}
