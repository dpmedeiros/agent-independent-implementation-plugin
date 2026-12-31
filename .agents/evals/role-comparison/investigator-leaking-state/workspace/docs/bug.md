# Columns vanish from exports

Since last week some people's sales exports arrive without the margin column, although they never hid it.
It comes and goes, and restarting the export worker makes it go away for a while. We think the template cache
added in `templates.py` hands one person's column list to the next; the plan is to remove the cache.
