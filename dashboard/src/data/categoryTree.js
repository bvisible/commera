//// Neoffice — added file (no upstream equivalent): the tree of neoffice_theme.shop_categories.get_categories (depth
//// first, siblings in the shop's order). What may be shown or moved is decided on the server, never here.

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

// Whether `name` is `ancestor` or sits under it: a category does not go into itself.
export function within(tree, name, ancestor) {
  for (let each = tree.byName.get(name); each; each = tree.byName.get(each.parent)) {
    if (each.name === ancestor) return true
  }
  return false
}

// Where a drop lands by the height of the pointer in the row (0 at its top, 1 at its bottom).
export function dropZone(at) {
  if (at < 0.28) return 'before'
  if (at > 0.72) return 'after'
  return 'inside'
}

function siblingsOf(tree, node) {
  return node.parent && tree.byName.has(node.parent) ? tree.children.get(node.parent) : tree.roots
}

// `moved` dropped before, after or inside `over`, as `shop_categories.move` takes it; null when nothing would move.
export function dropTarget(tree, root, moved, over, zone) {
  if (within(tree, over, moved)) return null
  const node = tree.byName.get(moved)
  const target = tree.byName.get(over)
  if (zone === 'inside') return node.parent === over ? null : { name: moved, parent: over, before: null }
  const all = siblingsOf(tree, target)
  const others = all.filter((name) => name !== moved)
  const before = zone === 'before' ? over : (others[others.indexOf(over) + 1] ?? null)
  const parent = target.parent ?? root
  if ((node.parent ?? root) === parent && before === (all[all.indexOf(moved) + 1] ?? null)) return null
  return { name: moved, parent, before }
}

// The arrows on a row's grip: 'up' and 'down' among its siblings, 'in' under the sibling above, 'out' beside its parent.
export function keyTarget(tree, root, name, direction) {
  if (direction === 'up') return moveTarget(tree, root, name, -1)
  if (direction === 'down') return moveTarget(tree, root, name, 1)
  const node = tree.byName.get(name)
  if (direction === 'in') {
    const siblings = siblingsOf(tree, node)
    const above = siblings[siblings.indexOf(name) - 1]
    return above ? { name, parent: above, before: null } : null
  }
  return node.parent && tree.byName.has(node.parent) ? dropTarget(tree, root, name, node.parent, 'after') : null
}
