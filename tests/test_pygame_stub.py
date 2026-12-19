# -*- coding: utf-8 -*-
"""
Test the minimal pygame stub provided in the repository.
"""
import unittest
import pygame

class TestPygameStub(unittest.TestCase):
    def test_display_set_mode_and_set_caption(self):
        surface = pygame.display.set_mode((640, 480))
        # set_caption should exist and be callable
        try:
            pygame.display.set_caption("Test")
        except Exception as e:
            self.fail("pygame.display.set_caption raised %s" % e)
        # set_mode should return an instance of pygame.Surface
        self.assertIsInstance(surface, pygame.Surface)

if __name__ == "__main__":
    unittest.main()
