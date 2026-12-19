# -*- coding: utf-8 -*-
"""
Test that pygame.stub has flip method.
"""
import unittest
import pygame

class TestPygameStubFlip(unittest.TestCase):
    def test_display_flip(self):
        # flip should exist and be callable without error
        try:
            pygame.display.flip()
        except Exception as e:
            self.fail("pygame.display.flip raised %s" % e)

if __name__ == "__main__":
    unittest.main()
