"""On-cart test of the own loader and free gaps (same code paths as the app's jobs).

Only block 0 (loader and name table) and the space after the last real game are written; every step is
checked, and at the end everything up to the end of the original games and the SRAM are compared with a backup.
Test games are copies of the own loader (64 KiB, no save).

Usage: gap_card_test.py backup_folder [snapshot_dir]
"""
import pathlib
import sys
import time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ezflash2 import addgame, edit, gaps, own_loader, remove  # noqa: E402
from ezflash2.cart import EZCart, items_from_image, MIB  # noqa: E402
from ezflash2.flash import ERASE  # noqa: E402


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def check(cond, msg):
    log(('ok: ' if cond else 'FAILED: ') + msg)
    if not cond:
        sys.exit(1)


def listing(c):
    its = c.items()
    names = c.menu_names(len(its) - 1)
    return its, [(x.title, hex(x.offset), x.size // 1024) for x in its], names


def main():
    folder = pathlib.Path(sys.argv[1])
    snaps = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path.home() / 'Documents' / 'EZFlash2Writer'
    snaps.mkdir(parents=True, exist_ok=True)
    ref, ref_sram = (folder / 'cart.bin').read_bytes(), (folder / 'sram.bin').read_bytes()
    ref_items = items_from_image(ref)
    games_end = ref_items[2].offset + ref_items[2].size          # end of Pokemon: nothing before it may move
    test_rom = own_loader.loader_bytes()

    with EZCart() as c:
        check(c.w.open_fw and c.present, 'open firmware and EZ-Flash II present')
        its = c.items()
        resume = own_loader.is_own(its[0]) and len(its) == 5 and c.menu_names(4)[-1] == 'Prueba hueco'
        if resume:
            log('resuming after step 2 (own loader installed, test game appended)')
            g1 = addgame.prepare(test_rom, 'Prueba hueco')
        else:
            check([(x.title, x.offset) for x in its] == [(x.title, x.offset) for x in ref_items],
                  'list as in the backup')
            its = steps_1_2(c, its, ref, ref_items, snaps, test_rom)
            g1 = addgame.prepare(test_rom, 'Prueba hueco')
        steps_3_6(c, snaps, test_rom, g1)

        # untouched: everything from the end of block 0 to the end of Pokemon, and the SRAM
        check(c.read(ERASE, games_end - ERASE) == ref[ERASE:games_end], 'FF6 and Pokemon identical to the backup')
        check(c.read_sram() == ref_sram, 'SRAM identical to the backup')
        log('status:', c.w.status())


def steps_1_2(c, its, ref, ref_items, snaps, test_rom):
    if True:
        # 1. own loader in place of the EZLoader
        p = own_loader.plan_install(c.read, its)
        log('EZLoader copy:', own_loader.save_original(c.read(0, its[0].size)))
        log('snapshot:', edit.snapshot(c, p.blocks(), snaps, 'prueba: antes de instalar el cargador propio'))
        gaps.apply(c, p)
        its, lst, names = listing(c)
        check(own_loader.is_own(its[0]) and its[0].header_ok, f'own loader is item 0 {lst}')
        check([(x.offset, x.size) for x in its] == [(x.offset, x.size) for x in ref_items], 'no item moved')
        check(c.read(0x18000, 0x8000) == ref[0x18000:0x20000], 'start of FF6 in block 0 untouched')

        # 2. a test game at the end (no gaps yet: append path)
        g1 = addgame.prepare(test_rom, 'Prueba hueco')
        edit.snapshot(c, addgame.touched_blocks(addgame.plan(c, g1, its)), snaps, 'prueba: antes de añadir')
        addgame.append(c, g1, its)
        its, lst, names = listing(c)
        check(len(its) == 5 and its[4].offset == 0x18D0000 and names[-1] == 'Prueba hueco', f'appended {lst}')
        return its


def steps_3_6(c, snaps, test_rom, g1):
    its = c.items()
    if True:
        # 3. remove EZLOADER2 (now in the middle): it becomes a gap, the game after it stays put
        p = gaps.plan_remove(c.read, its, 3, addgame.password_table(c))
        edit.snapshot(c, p.blocks(), snaps, 'prueba: antes de quitar')
        gaps.apply(c, p)
        its, lst, names = listing(c)
        check(its[3].is_gap and its[3].size == 0x10000 and its[4].offset == 0x18D0000, f'gap left {lst} {names}')

        # 4. a game of exactly the gap's size goes into it
        g2 = addgame.prepare(test_rom, 'Relleno')
        p = gaps.plan_add(c.read, its, g2, addgame.password_table(c))
        check(p is not None and p.offset == 0x18C0000 and p.gap_left == 0, 'plan: into the gap, exact fit')
        edit.snapshot(c, p.blocks(), snaps, 'prueba: antes de rellenar', with_sram=p.sram_clear is not None)
        gaps.apply(c, p)
        its, lst, names = listing(c)
        check(not its[3].is_gap and names[2] == 'Relleno'
              and c.read(0x18C0000 + 0xC0, 0x1000) == g2.image[0xC0:0x10C0], f'gap filled {lst} {names}')

        # 5. gap again, then compact: the last game moves down to 0x18C0000
        p = gaps.plan_remove(c.read, its, 3, addgame.password_table(c))
        gaps.apply(c, p)
        its = c.items()
        region_end = (its[-1].offset + its[-1].size + ERASE - 1) // ERASE * ERASE
        image = c.read(0, region_end)
        check(image == c.read(0, region_end), 'region read twice, identical')
        sram = c.read_sram()
        r = remove.compose(image, its, 3, addgame.password_table(c), sram)
        res = remove.RemoveResult(r.image, region_end, r.sram if r.sram != sram else None, None)
        edit.snapshot_from_image(image, remove.changed_blocks(image, res.image), snaps, 'prueba: antes de compactar',
                                 sram if res.sram is not None else None)
        t = time.time()
        remove.apply(c, image, res)
        its, lst, names = listing(c)
        check(len(its) == 4 and its[3].offset == 0x18C0000 and names[-1] == 'Prueba hueco',
              f'compacted in {time.time() - t:.1f} s {lst} {names}')
        check(c.read(0x18C0000, 0x10000)[0xC0:] == g1.image[0xC0:], 'moved game intact')

        # 6. leave a gap in the middle to look at on the GBA: add one more game, remove the one before it
        g3 = addgame.prepare(test_rom, 'Prueba final')
        addgame.append(c, g3, c.items())
        its = c.items()
        p = gaps.plan_remove(c.read, its, 3, addgame.password_table(c))
        gaps.apply(c, p)
        its, lst, names = listing(c)
        check(its[3].is_gap and names == ['FF6ADVANCE', 'Pokemon Verde Hoja', '(libre)', 'Prueba final'],
              f'final state {lst} {names}')


if __name__ == '__main__':
    main()
