// //// Neoffice — added file (no upstream equivalent): a component that has `<template v-if #default>` drops everything written
// //// beside it while the condition holds, with no warning: the window of a list opened only while the list was empty.
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { test } from 'node:test'
import { parse } from 'vue/compiler-sfc'

const SRC = new URL('../../src/', import.meta.url)
const [ELEMENT, COMMENT, TEXT] = [1, 3, 2]

const slotOf = (node) => node.type === ELEMENT && node.tag === 'template' && node.props.find((prop) => prop.name === 'slot')
const isDefaultSlot = (node) => slotOf(node) && (slotOf(node).arg?.content ?? 'default') === 'default'
const isDropped = (node) => node.type !== COMMENT && !(node.type === TEXT && !node.content.trim()) && !slotOf(node)

function droppedBeside(node, found = []) {
  const children = node.children ?? []
  if (children.some(isDefaultSlot)) found.push(...children.filter(isDropped).map((child) => child.loc.start.line))
  children.forEach((child) => droppedBeside(child, found))
  return found
}
const inSource = (source) => droppedBeside(parse(source, { ignoreEmpty: false }).descriptor.template?.ast ?? {})

test('what is written beside a default slot is found', () => {
  assert.deepEqual(inSource('<template><Card><template v-if="rows" #default>a</template><Window /></Card></template>'), [1])
  assert.deepEqual(inSource('<template><Card><template #actions>a</template><Window /></Card></template>'), [])
})

test('no component of the dashboard writes something beside its own default slot', () => {
  const files = readdirSync(SRC, { recursive: true }).filter((name) => name.endsWith('.vue'))
  assert.ok(files.length > 100)
  const found = files.flatMap((name) => inSource(readFileSync(new URL(name, SRC), 'utf8')).map((line) => `${name}:${line}`))
  assert.deepEqual(found, [])
})
