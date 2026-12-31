# Waitlists

Each class gets a waitlist.

- Booking a full class puts the member on the waitlist and `Studio.book` returns `"waitlisted"`.
- A waitlist holds at most as many members as the class capacity. Booking past that raises `ClassFull`.
- A member appears at most once per class, on the roster or the waitlist. Booking again raises `ValueError`.
- Suspended members can't join either list.
- Cancelling a roster spot promotes the longest-waiting member who isn't suspended. Suspended members keep
  their place in line. `Studio.cancel` returns the promoted member's name, or `None` if nobody moved up.
- A waitlisted member can cancel. That removes them from the waitlist and promotes nobody.
- Cancelling for a member on neither list still raises `KeyError`.
- `Studio.save` and `Studio.load` keep waitlists. Data saved before this feature still loads.
- `GymClass.waitlist` is the list of waiting members, longest-waiting first.
- The `cancel` command prints `bo: cancelled`, followed by ` (ana moved up)` when someone was promoted.
- The `list` command adds a second line `waitlist: cy, dee` when anyone is waiting.
