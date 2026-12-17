"""Представление реальных интервалов съёмки без заполнения перерывов."""


def part_timing(order, number, start, end):
    def minute(value):
        return value.hour * 60 + value.minute

    parts = order.parts
    intervals = [(start, end)]
    if 0 < number <= len(parts):
        slots = parts[number - 1]
        if slots and minute(slots[0][0]) == start and minute(slots[-1][1]) <= end:
            intervals = [(minute(a), minute(b)) for a, b in slots]
            intervals[-1] = (intervals[-1][0], end)
    label = ', '.join(f'{a // 60:02d}:{a % 60:02d}–{b // 60:02d}:{b % 60:02d}' for a, b in intervals)
    return label, sum(b - a for a, b in intervals)
