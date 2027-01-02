module Shipping
  FREE_FROM = 100

  def self.cost(total)
    total >= FREE_FROM ? 0 : 12
  end
end
