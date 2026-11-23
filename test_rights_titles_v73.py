"""Raw announcement titles can contain literal Chinese <book names>."""
import unittest
from research.verify_rights_titles_v73 import normalize_title


class LiteralTitleBoundaries(unittest.TestCase):
    def test_literal_chinese_angle_brackets_are_not_markup(self):
        title='《关于解除<附条件生效的非公开发行股份认购协议>及其补充协议》的公告'
        self.assertEqual(normalize_title(title),title)

    def test_only_highlight_tags_are_removed_and_entities_decoded(self):
        self.assertEqual(normalize_title('关于<em class="hl">股份</em>及&lt;协议&gt;的公告'),
                         '关于股份及<协议>的公告')


if __name__=='__main__':
    unittest.main()
