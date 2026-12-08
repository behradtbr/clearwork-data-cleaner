import csv
from pathlib import Path
import pytest
from app.cleaning import ColumnRule, Recipe, clean, escape_formula, parse_number, profile
SAMPLES = Path(__file__).resolve().parents[1] / 'samples'


def test_golden_mixed_data(tmp_path):
    source = SAMPLES / 'contacts.csv'; before = source.read_bytes()
    recipe = Recipe.model_validate_json((SAMPLES / 'recipe.json').read_text())
    output = tmp_path / 'out.csv'; report = clean(source, output, recipe)
    assert list(csv.reader(output.open())) == [
        ['name', 'email', 'balance', 'account'],
        ['Alice Morgan', 'alice@example.com', '1250.50', '00120'],
        ['Bob Smith', 'bob@example.com', '42', '00121'],
        ['Cara Jones', 'cara@example.com', 'unknown', '00122'],
        ['Dana Cole', 'dana@example.com', '-12.50', '00123']]
    assert report['input_rows'] == 6 and report['output_rows'] == 4
    assert report['duplicates_removed'] == 1 and report['empty_rows_removed'] == 1
    assert report['invalid_numeric'] == 1
    assert source.read_bytes() == before
    second = tmp_path / 'again.csv'; repeated = clean(source, second, recipe)
    assert second.read_bytes() == output.read_bytes()
    assert repeated['output_sha256'] == report['output_sha256']
    assert not list(tmp_path.glob('*.sqlite'))


@pytest.mark.parametrize(('raw', 'expected'), [('00120', '120'), ('$1,250.50', '1250.50'), ('-12.5', '-12.5'), ('+€12', '12')])
def test_numbers(raw, expected): assert str(parse_number(raw)) == expected


@pytest.mark.parametrize('raw', ['1,23', 'NaN', 'Infinity', '1e309', '12abc', '=12', '(12)', '1.2.3'])
def test_ambiguous_numbers_rejected(raw):
    with pytest.raises(ValueError): parse_number(raw)


def test_invalid_bounds_missing_and_rejection(tmp_path):
    source = tmp_path / 'in.csv'; source.write_text('name,amount\n Ａ  Lee ,12\nB,bad\nC,\nD,999\n')
    output = tmp_path / 'out.csv'
    recipe = Recipe(columns=[ColumnRule(column='name', unicode_normalize=True, collapse_spaces=True, case='lower'), ColumnRule(column='amount', kind='number', fill_missing='0', invalid='blank', maximum=100)])
    report = clean(source, output, recipe)
    assert list(csv.reader(output.open()))[1:] == [['a lee', '12'], ['b', ''], ['c', '0'], ['d', '999']]
    assert report['invalid_numeric'] == 1 and report['out_of_range'] == 1
    with pytest.raises(ValueError): clean(source, output, Recipe(columns=[ColumnRule(column='amount', kind='number', invalid='reject')]))
    assert not output.exists()
    with pytest.raises(ValueError): clean(source, output, Recipe(columns=[ColumnRule(column='nonexistent')]))


@pytest.mark.parametrize('data', ['a,a\n1,2\n', ',b\n1,2\n', 'a,b\n1\n', 'a,b\n1,2,3\n', '', 'a\n' + 'x' * 65537])
def test_bad_csv(data, tmp_path):
    path = tmp_path / 'bad.csv'; path.write_text(data)
    with pytest.raises((ValueError, csv.Error)): profile(path)


@pytest.mark.parametrize('value', ['=HYPERLINK("x")', '+cmd', '-cmd', '@SUM(A1)', '  =1', '\t42', '\r=1'])
def test_formula_safety(value): assert escape_formula(value).startswith("'")


def test_no_implicit_id_coercion_and_safe_headers(tmp_path):
    source = tmp_path / 'in.csv'; source.write_text('=danger,id\n=1,00120\n-12,-00120\n')
    target = tmp_path / 'out.csv'; report = clean(source, target, Recipe())
    assert list(csv.reader(target.open())) == [["'=danger", 'id'], ["'=1", '00120'], ['-12', '-00120']]
    assert report['formula_cells_escaped'] == 1 and report['changed_cells'] == 0


def test_recipe_schema():
    with pytest.raises(ValueError): Recipe(columns=[ColumnRule(column='a'), ColumnRule(column='a')])
    with pytest.raises(ValueError): Recipe.model_validate({'remove_anything': True})
    with pytest.raises(ValueError): ColumnRule(column='a', minimum=10, maximum=1)


def test_utf8_byte_limit_and_csv_bom(tmp_path):
    source = tmp_path / 'unicode.csv'; source.write_text('name\n' + 'آ' * 40000, encoding='utf-8')
    with pytest.raises(ValueError, match='64 KiB'): profile(source)
    source.write_text('\ufeffid,name\n0012,مریم\n', encoding='utf-8')
    assert profile(source)['preview'] == [['0012', 'مریم']]
