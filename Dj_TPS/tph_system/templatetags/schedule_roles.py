from django import template


register = template.Library()

# Общая расшифровка для меток сотрудников и легенды на главной странице.
ROLE_BADGES = {
    'Администратор': ('АДМ', 'admin'),
    'Фотограф': ('ФОТ', 'photo'),
    'Универсальный фотограф': ('УН', 'universal'),
    'Супер универсал (JJ)': ('СУ', 'super-universal'),
    'Админ-ретушер (JJ)': ('АР', 'admin-retouch'),
    'Ретушер (JJ)': ('РЕТ', 'retouch'),
    'Видеограф': ('ВИД', 'video'),
    'Выездной фотограф': ('ВЫЕЗД', 'outgoing'),
    'Роль не указана': ('—', 'unset'),
}


@register.inclusion_tag('tph_system/includes/schedule_staff_row.html')
def schedule_staff_row(shift):
    role = shift.position or 'Роль не указана'
    short_name, variant = ROLE_BADGES.get(role, (role, 'unset'))
    return {'shift': shift, 'role': role, 'role_short': short_name, 'role_variant': variant}


@register.simple_tag
def schedule_role_legend():
    return [{'name': role, 'short': short_name} for role, (short_name, _) in ROLE_BADGES.items()]
