"""tools/peq.py's stock-free parts; compile_common and patch_player link against stock (# pragma: no mutate block).
Not test_peq.py: test/fw has one, and neither folder is a package, so pytest can't collect both."""
import build
import peq
import pytest


def test_function_macros_call_each_stock_function_at_its_address():
    got = peq.function_macros({'_create_vector': '0x401000u', 'vector_init': '0x402000u', 'not_stock': '0x403000u'})
    # _create_vector is void *(const char *), vector_init void (void *); a name stock lacks gets no macro
    assert got == ['#define _create_vector ((void * (*)(const char *))0x401000u)',
                   '#define vector_init ((void (*)(void *))0x402000u)']
    assert len(peq.function_macros(dict.fromkeys(build.FUNCTIONS, '0'))) == len(build.FUNCTIONS)


def test_stock_calls_load_imports_from_demos_got_and_jump_to_local_functions():
    got = {'sqlite3_exec': 0xa3fe28}
    assert peq.stock_call('sqlite3_exec', 0x77b800, build.GP, got) == [
        'lui $gp, 164', 'ori $gp, $gp, 288', 'lw $t9, -760($gp)', 'jr $t9', 'nop']
    assert peq.stock_call('toolsGetMusicInfo', 0x5dcb48, build.GP, got) == [
        'lui $t9, 93', 'j 0x5dcb48', 'ori $t9, $t9, 52040']


def test_stock_import_must_fit_the_signed_load_offset():
    for offset in (-32768, 32767):
        assert peq.stock_call('f', 0, build.GP, {'f': build.GP + offset})[2] == f'lw $t9, {offset}($gp)'
    for offset in (-32769, 32768):
        with pytest.raises(ValueError, match='^f GOT entry out of reach$'):
            peq.stock_call('f', 0, build.GP, {'f': build.GP + offset})


def test_stock_functions_take_stock_types():
    # patch/stock_types.h: a FUNCTIONS entry added the old way, or put back to void * by a merge, fails here
    objects = ('widget_', 'canvas_', 'vgcanvas_', 'window_', 'dialog_', 'slider_', 'slide_menu_', 'scroll_',
               'table_client_', 'text_selector_', 'hscroll_label_', 'label_', 'list_view_', 'list_item_', 'image_',
               'button_', 'edit_', 'pages_', 'input_method_')
    for name, (ret, args) in build.FUNCTIONS.items():
        assert 'int (*)(void *, void *)' not in args, name  # a handler is given its event
        if name.startswith(objects) and name != 'slide_menu_on_scroll_done':  # that one is stock's (ctx, event)
            assert not args.startswith('void *'), name
        if name.endswith('_create') or name in ('window_manager', 'widget_factory', 'image_manager', 'input_method',
                                                 'font_manager'):
            assert ret != 'void *', name


def test_the_stack_guard_s_files_are_the_payload_s_and_the_others_have_none():
    """A file renamed or gone would lose its guard with nothing said."""
    assert build.GUARDED <= {*build.NAVIGATION, *peq.UI_SOURCES}
    assert build.guard('tags.c') == ['-fstack-protector'] and build.guard('stack_guard.c') == []
