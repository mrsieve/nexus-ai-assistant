"""
tests/test_output_simulator.py
────────────────────────────────
R4: the predicted output must match what Python really prints.
"""
import contextlib
import io
import time

import pytest

from FixCode.output_simulator import NOTE_LIMIT, NOTE_UNKNOWN, simulate_output


def _real_output(code: str) -> list:
    """What Python really prints (only used on the fixed samples below)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(code, {"__name__": "sample"})
    return out.getvalue().rstrip("\n").split("\n")


@pytest.mark.parametrize("code", [
    "x = 3\nif x > 5:\n    print('big')\nelse:\n    print('small')",
    "x = 1\nprint(x)\nx = 2\nprint(x)",
    "print(0 or 5, 1 and 2, not 0)",
    "for i in range(3):\n    print(i, end=' ')",
    "for i, n in enumerate(['a', 'b'], 1):\n    print(f'{i}. {n}')",
    "n = 0\nwhile True:\n    n += 1\n    if n == 2:\n        continue\n"
    "    if n > 3:\n        break\n    print(n)",
    "def fact(n):\n    if n <= 1:\n        return 1\n    return n * fact(n - 1)\nprint(fact(5))",
    "def f(a, b=2, *c, k=1, **d):\n    print(a, b, c, k, d)\nf(1)\nf(1, 3, 4, k=6, z=7)",
    "count = 0\ndef inc():\n    global count\n    count += 1\ninc()\ninc()\nprint(count)",
    "print(f'{3.14159:.2f}|{5:>4}|{1000000:,}')",
    "w = ['bb', 'a']\nw.sort(key=lambda s: len(s))\nprint(w, w[::-1], [x * 2 for x in w])",
    "d = {'a': 1}\nd['b'] = 2\nfor k, v in d.items():\n    print(k, v)",
    "try:\n    int('x')\nexcept ValueError as e:\n    print('bad', e)\nfinally:\n    print('end')",
    "a = [1, 2, 3, 4]\nfor x in a:\n    a.remove(x)\nprint(a)",
    "class Animal:\n    count = 0\n    def __init__(self, name):\n        self.name = name\n"
    "        Animal.count += 1\n    def speak(self):\n        return f'{self.name} speaks'\n"
    "class Dog(Animal):\n    def speak(self):\n        return super().speak() + ': Woof'\n"
    "    def __str__(self):\n        return f'Dog({self.name})'\n"
    "d = Dog('Rex')\nprint(d, d.speak(), isinstance(d, Animal), Animal.count, [type(d).__name__])",
    "class Acc:\n    def __init__(self):\n        self.__b = 0\n    @property\n    def b(self):\n"
    "        return self.__b\n    def add(self, n):\n        if n <= 0:\n"
    "            raise ValueError('bad')\n        self.__b += n\n        return self\n"
    "    def __eq__(self, o):\n        return self.b == o.b\n    def __len__(self):\n        return self.b\n"
    "a = Acc().add(5)\nprint(a.b, len(a), a == Acc())\ntry:\n    a.add(0)\n"
    "except ValueError as e:\n    print('no', e)",
    "class E(Exception):\n    def __init__(self, code):\n        super().__init__(f'code {code}')\n"
    "        self.code = code\ntry:\n    raise E(3)\nexcept E as e:\n    print(e, e.code)",
    "print('Hi %s' % 'a', '{} {n}'.format(1, n=2), type(5), sep='-')",
])
def test_matches_real_python(code):
    assert simulate_output(code) == _real_output(code)


@pytest.mark.parametrize("code, error", [
    ("nums = [1]\nprint(nums[1])", "IndexError: list index out of range"),
    ("print(10 / 0)", "ZeroDivisionError: division by zero"),
    ("print(missing)", "NameError: name 'missing' is not defined"),
    ("nums = [1]\nnums.add(2)", "AttributeError"),
    ("class A:\n    def __init__(self):\n        self.__x = 1\nprint(A().__x)",
     "AttributeError: 'A' object has no attribute '__x'"),
    ("class A:\n    def hi():\n        pass\nA().hi()",
     "TypeError: A.hi() takes 0 positional arguments but 1 was given"),
    ("def add(a, b):\n    return a + b\nadd(1)", "missing 1 required positional argument: 'b'"),
])
def test_shows_the_error_python_would_show(code, error):
    assert error in simulate_output(code)[-1]


def test_output_before_the_error_is_kept():
    assert simulate_output("print('a')\nprint(1 / 0)")[0] == "a"


def test_unknown_input_never_guesses_a_branch():
    code = ("n = int(input())\nif n > 5:\n    print('big')\nelse:\n    print('small')\n"
            "print('end')")
    assert simulate_output(code) == [NOTE_UNKNOWN, "end"]


@pytest.mark.parametrize("code", [
    "while True:\n    pass",
    "while True:\n    print(1)",
    "def f():\n    f()\nf()",
    "x = [1]\nfor i in x:\n    x.append(i)",
    "x = [1]\nfor i in range(60):\n    x = [x, x]\nprint(x)",
    "print(sum(range(10 ** 12)))",
])
def test_endless_code_stops_quickly(code):
    start = time.time()
    assert simulate_output(code)[-1] == NOTE_LIMIT
    assert time.time() - start < 5


def test_object_changed_by_unknown_value_shows_question_mark():
    code = ("class A:\n    def __init__(self):\n        self.b = 0\n    def add(self, x):\n"
            "        if x > 0:\n            self.b += x\n"
            "a = A()\nsame = a\na.add(int(input()))\nprint(same.b)")
    assert simulate_output(code) == ["?"]


def test_code_is_never_really_run(tmp_path):
    target = tmp_path / "x.txt"
    simulate_output(f"open({str(target)!r}, 'w').write('hi')\n"
                    f"__import__('os').mkdir({str(tmp_path / 'd')!r})")
    assert list(tmp_path.iterdir()) == []
