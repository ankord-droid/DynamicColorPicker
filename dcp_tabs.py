"""Pure helpers for the floating panel's scrollable tab strip."""
def tab_window(count, active, capacity, offset=0):
    capacity = max(1, min(count, capacity))
    offset = max(0, min(offset, count-capacity))
    if active < offset:
        offset = active
    elif active >= offset+capacity:
        offset = active-capacity+1
    return offset, min(count, offset+capacity)


def next_name(layouts):
    used = {layout["name"] for layout in layouts}
    return next(str(i) for i in range(1,100) if str(i) not in used)


def remap_profiles(profiles, index, insert):
    result = {}
    for exe, value in profiles.items():
        if not isinstance(value, int):
            result[exe] = value
        elif insert:
            result[exe] = value+1 if value>=index else value
        elif value == index:
            continue
        else:
            result[exe] = value-1 if value>index else value
    return result
