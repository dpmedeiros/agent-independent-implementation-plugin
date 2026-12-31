from reportkit.render import render


def handle(request):
    """One long-lived worker process serves many users' requests."""
    return render(request["report"], request["rows"], request.get("preferences", {}))
