# //// Neoffice — added file (no upstream equivalent)
"""The links a menu leaves out: a hidden category, terms nobody wrote."""


# The shop's categories (webshop_catalog/category_pages.py).
def drop_hidden_categories(nodes):
	"""The menu without the categories switched off: an entry that links only those leaves, with what sits under it."""
	from commera.webshop_catalog.category_pages import get_hidden_groups

	hidden = get_hidden_groups()
	if not hidden:
		return nodes
	kept = []
	for node in nodes:
		if node["link_type"] == "Item Group" and node["item_groups"]:
			node["item_groups"] = [group for group in node["item_groups"] if group not in hidden]
			if not node["item_groups"]:
				continue
		node["children"] = drop_hidden_categories(node["children"])
		kept.append(node)
	return kept


# The terms of sale have a page only while they have a text (commera_b2b/terms.py).
def drop_missing_terms_links(nodes):
	"""The menu without the links typed to a page of the terms that answers 404; one that heads entries stays, as
	their heading."""
	from commera.commera_b2b.terms import is_missing_terms_link

	kept = []
	for node in nodes:
		if node["link_type"] == "URL" and is_missing_terms_link(node["url"]):
			if not node["children"]:
				continue
			node["href"] = None
		kept.append(node)
	return kept
