require "minitest/autorun"
require_relative "../lib/shipping"

class ShippingTest < Minitest::Test
  def test_free_from_the_threshold
    assert_equal 12, Shipping.cost(100)
  end
end
