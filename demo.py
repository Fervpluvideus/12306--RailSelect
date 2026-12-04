from planner import *
# Entirely fictional dataset. Never use these for ticket purchase.
def row(code,a,b,st,at,dur,seats,identity=None):
    return {'train_code':code,'train_no':identity or code,'start_train_date':'DEMO','from_station':a,'to_station':b,'start_time':st,'arrive_time':at,'duration':dur,'can_web_buy':'Y','ticket_price':{SEATS[k][1]:v for k,v in seats.items()},**{k:'有' for k in seats}}
class Demo:
    count=0
    def __init__(self): self.warnings=['模拟数据：车站、车次、余票、价格均为虚构。']; self.count=0
    def tickets(self,a,b,d):
        self.count+=1
        data={('甲站','丁站'):[row('K001','甲站','丁站','15:00','08:00','17:00',{'hard_seat':150,'hard_sleeper':390}),row('G001','甲站','丁站','09:00','17:00','08:00',{'second_class':680}),row('K002','甲站','丁站','15:30','08:30','17:00',{})],('甲站','乙站'):[row('K001','甲站','乙站','15:00','22:50','07:50',{'hard_seat':85}),row('K002','甲站','乙站','15:30','23:00','07:30',{'hard_seat':80}),row('G002','甲站','乙站','18:30','21:40','03:10',{'second_class':210})],('乙站','丁站'):[row('K001','乙站','丁站','23:00','08:00','09:00',{'hard_sleeper':170}),row('K002','乙站','丁站','23:10','08:30','09:20',{'hard_sleeper':165}),row('Z003','乙站','丁站','22:30','07:00','08:30',{'hard_sleeper':190})]}
        return data.get((a,b),[])
    def stops(self,row,a,b,d):
        self.count+=1
        return [{'station_name':a},{'station_name':'乙站','start_time':'23:00'},{'station_name':b}] if row['train_code'].startswith('K') else []
    def transfer(self,a,b,d):
        self.count+=1
        return [{'from_station':a,'middle_station':'乙站','to_station':b,'first_leg_train_code':'G002','second_leg_train_code':'Z003'}]
