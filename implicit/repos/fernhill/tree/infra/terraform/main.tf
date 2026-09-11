terraform {
  required_version = ">= 1.6"
}

module "shop_prod" {
  source  = "./modules/service"
  name    = "shop-api"
  replicas = 3
}

module "payments_prod" {
  source  = "./modules/service"
  name    = "payments"
  replicas = 2
}
