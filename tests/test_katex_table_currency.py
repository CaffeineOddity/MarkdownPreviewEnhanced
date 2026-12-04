"""表格和正文里的货币金额不被当成一对行内公式 (issue #28)."""
import unittest

from mpe_core.md_renderer import render


def _body(text):
    """走生产渲染入口，只打开数学，关掉与金额无关的扩展。"""
    return render(
        text,
        strip_yaml=False,
        enable_math=True,
        enable_emoji=False,
        enable_task_lists=False,
        enable_toc=False,
        enable_footnotes=False,
    )["body_html"]


class TestKatexTableCurrency(unittest.TestCase):
    def test_bold_prices_stay_in_their_cells(self):
        html = _body(
            "| Item    | First price | Quantity | Second price |\n"
            "| ------- | ----------- | -------- | ------------ |\n"
            "| Example | **$12,340** | 42       | **$291,78**  |\n"
        )
        self.assertIn("<strong>$12,340</strong>", html)
        self.assertIn("<strong>$291,78</strong>", html)
        self.assertRegex(html, r"<td[^>]*>\s*42\s*</td>")
        self.assertNotIn("mdpp-math", html)
        first = html.find("<strong>$12,340</strong>")
        quantity = html.find(">42<")
        second = html.find("<strong>$291,78</strong>")
        self.assertGreater(quantity, first)
        self.assertGreater(second, quantity)

    def test_bold_currency_pair_in_prose_is_not_math(self):
        html = _body("Cost **$12,340** and **$291,78**.")
        self.assertIn("<strong>$12,340</strong>", html)
        self.assertIn("<strong>$291,78</strong>", html)
        self.assertNotIn("mdpp-math", html)

    def test_inline_math_in_table_cell_still_renders(self):
        html = _body("| value |\n| ----- |\n| $x^2$ |\n")
        self.assertIn('data-tex="x^2"', html)

    def test_closed_formula_starting_with_digit_is_still_math(self):
        html = _body("Compute $1+1=2$ now.")
        self.assertIn('data-tex="1+1=2"', html)


if __name__ == "__main__":
    unittest.main()
